/** ModeChip.tsx's tap-vs-hold decision logic, pulled out pure so it can be
 * driven without a DOM (this repo carries no DOM/component-rendering test
 * harness — AGENTS.md's own "Tests" section — scripts/check_mode_chip_hold.mjs
 * transpiles this module with esbuild and drives it directly, the same
 * precedent scripts/check_testbed_edge_knobs.mjs/check_house_summary.mjs
 * already use).
 *
 * The component binds `useHoldToConfirm` (progress ring, fires `onConfirm`
 * once a ~1s hold completes) to a `<Link to="/house">`. A short tap must
 * still navigate; a completed hold must toggle house lighting and must
 * NOT also navigate — both are one gesture on one element. These two
 * functions are the exact swallow/navigate decision the component's
 * onClick-capture (pointer path) and onKeyUp (keyboard path) apply; see
 * ModeChip.tsx's own header comment for why each path needs its own
 * handler (a completed hold always produces a trailing pointer `click`,
 * but `useHoldToConfirm`'s `onKeyDown` already `preventDefault()`s the
 * native anchor activation, so the keyboard short-press case has no
 * native click left to navigate it). */

/** Pointer path: a click follows EVERY completed gesture (hold or not) —
 * swallow it only when the hold just fired.
 *
 * NOTE: since the DOUBLE TAP shipped (below) the component no longer lets
 * the browser follow the `<Link>` even when this answers true — a single
 * tap's navigation is DEFERRED by `DOUBLE_TAP_MS` so a second tap can
 * claim the gesture instead. This function still decides whether the
 * gesture counts as a tap at all; `classifyTap` decides what the tap
 * then does. */
export function shouldNavigateOnClick(holdJustFired: boolean): boolean {
  return !holdJustFired;
}

/** DOUBLE TAP = THE SAME TOGGLE AS PRESS-AND-HOLD (the Admiral,
 * 2026-12-01: "let's make it so double tapping the house icon toggles it
 * from on and off, just like press and hold"). The window two taps must
 * fall inside, in ms — long enough for a deliberate double tap on a
 * phone, short enough that a single tap's navigation does not feel
 * delayed. */
export const DOUBLE_TAP_MS = 320;

/** What this tap is: the FIRST of a possible double tap, or the SECOND.
 *
 * `prevTapAt` is when the previous tap landed (ms, same clock as `now`),
 * or null when there is no tap pending. The component uses this to keep
 * the first tap of a double tap from ALSO navigating: a 'first' tap only
 * ARMS the navigation (a `DOUBLE_TAP_MS` timer), and a 'second' tap
 * cancels that timer and toggles house lighting instead. So the first tap
 * never navigates and then gets toggled on top of — the ask's own "does
 * not also trigger the single-tap action in a way that misbehaves".
 *
 * A tap exactly ON the boundary counts as the second: the window is
 * inclusive, so a borderline double tap toggles rather than navigating
 * and silently dropping the second tap. */
export function classifyTap(prevTapAt: number | null, now: number): 'first' | 'second' {
  if (prevTapAt === null) return 'first';
  const gap = now - prevTapAt;
  // A negative gap means the clock went backwards (a system clock change
  // mid-gesture): treat it as a fresh first tap rather than a double.
  return gap >= 0 && gap <= DOUBLE_TAP_MS ? 'second' : 'first';
}

/** A click the BROWSER should handle itself — a middle click, or one with
 * a modifier held (open in a new tab/window, which is a real thing to do
 * with a link to the House page). The double-tap/deferred-navigation
 * machinery stays out of the way of those entirely. */
export function isBrowserOwnedClick(
  e: { button?: number; metaKey?: boolean; ctrlKey?: boolean;
       shiftKey?: boolean; altKey?: boolean },
): boolean {
  return Boolean(e.button && e.button !== 0)
    || Boolean(e.metaKey) || Boolean(e.ctrlKey)
    || Boolean(e.shiftKey) || Boolean(e.altKey);
}

/** Keyboard path: only Enter/Space release the hold's key-hold gesture,
 * and only when the hold did NOT complete does the short press still
 * need to navigate (there is no native click left to do it for us). */
export function shouldNavigateOnKeyUp(key: string, holdJustFired: boolean): boolean {
  return (key === 'Enter' || key === ' ') && !holdJustFired;
}

/** The tooltip text — the base chip title (house/houseSummary.ts's own
 * `chipLine().title`) plus the gesture instructions, in one place so the
 * wording can't drift between the component and this module's own tests. */
export function holdTooltip(baseTitle: string, what = 'house lighting'): string {
  return `${baseTitle} — double tap or hold to turn ${what} on/off`;
}

/** The toast line for a successful toggle. */
export function toggleResultMessage(enabled: boolean, program = false): string {
  const what = program ? 'The house program' : 'House lighting';
  return `${what} turned ${enabled ? 'on' : 'off'}`;
}

/** The toast line for a refused/failed write — never a silent or a faked
 * state; the API's own error message is what's shown. */
export function toggleErrorMessage(detail: string, program = false): string {
  return `Could not change ${program ? 'the house program' : 'house lighting'}: ${detail}`;
}

export interface HouseSettingsPutResult {
  settings: { enabled: boolean };
  lighting?: { enabled?: boolean } | null;
}

/** `PUT /house/settings` only echoes a `lighting` key when `enabled`
 * actually changed (spectra/api/house.py's `put_settings`) — fall back to
 * the plain `settings.enabled` it always returns, never assume a change
 * that didn't happen landed. */
export function resolveEnabledFromResponse(res: HouseSettingsPutResult): boolean {
  return res.lighting?.enabled ?? res.settings.enabled;
}
