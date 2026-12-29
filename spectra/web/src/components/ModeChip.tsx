/** HOUSE LIGHTING's chip — first in the shared top bar on every page:
 * "Mode: Evening · HA", "Mode: Evening · ♪" while music has the room,
 * "· not applied" when SPECTRA does not hold the room, "· off" muted when
 * HouseSettings.enabled is false. A short tap opens the House page. Reads
 * the `lighting` key of the engine status the app already polls; no extra
 * request. The words live in house/houseSummary.ts so the chip and the
 * House page's Now panel can never disagree.
 *
 * HOLD TO TOGGLE (his ask, 2026-10-06: "pressing and holding the house
 * mode button on the top bars should turn it on and off") — a ~1s hold
 * flips the cutover switch, same `useHoldToConfirm` progress-ring gesture
 * ReleaseButton.tsx uses, so holding shows a visible fill rather than
 * firing blind. `useToggleHouseEnabled` (queries.ts) reads the switch
 * fresh before writing and folds the PUT's own returned state back into
 * the engine-status cache, so this chip shows the CONFIRMED new state —
 * never an assumed one — the instant the write lands.
 *
 * A short tap must still navigate and a completed hold must NOT — both
 * are one gesture on one element, so the click that follows a fired hold
 * is swallowed (`firedRef` + `onClickCapture`), the same shape
 * `useLongPress.ts`'s own onClickCapture swallow already uses elsewhere in
 * this app. Keyboard: `useHoldToConfirm`'s `onKeyDown` already
 * `preventDefault()`s Enter/Space before the native anchor activation can
 * fire, so a short key press must navigate manually here (there is no
 * native click left to do it), while a completed hold must not.
 *
 * DOUBLE TAP DOES THE SAME TOGGLE (his ask, 2026-12-01: "let's make it so
 * double tapping the house icon toggles it from on and off, just like
 * press and hold"). Two taps inside `DOUBLE_TAP_MS` toggle; one tap still
 * navigates. The first tap of a double tap must not navigate and then be
 * toggled on top of, so a single tap's navigation is DEFERRED by that same
 * window: the `<Link>`'s own navigation is always prevented and a tap
 * instead ARMS a timer (`navTimerRef`) that navigates when the window
 * closes; a second tap inside it clears the timer and toggles. The cost is
 * ~320 ms of latency on opening the House page, which is the only way to
 * have both gestures on one element without one of them firing wrongly.
 * A middle/modifier click (`isBrowserOwnedClick`) is left to the browser
 * untouched, so "open House in a new tab" still works. The KEYBOARD path
 * is deliberately unchanged — Enter/Space navigate on release and a held
 * Enter toggles; there is no "double Enter", because the keyboard already
 * has the hold gesture and deferring its navigation would slow the one
 * input method that cannot double-tap.
 *
 * `firedRef` is cleared at the START of every new gesture (pointerdown /
 * a fresh non-repeat keydown), never on a timer — a timer raced the real
 * hold duration during eye-check verification: a hold that fires at the
 * ~1s mark but is held a little LONGER before release (the ordinary
 * case — nothing requires him to release at exactly 1000ms) let a
 * short-lived reset clear the flag before the trailing click/keyup ever
 * arrived, so the swallow silently stopped swallowing and the chip both
 * toggled AND navigated. Clearing on the next gesture's own start instead
 * self-heals the one case a timer was guarding (a pointer dragged off the
 * chip after a hold completes, so no click ever follows) without ever
 * expiring while the current gesture is still live.
 *
 * ON THE NEW SYSTEM (the ownership record names the other engine) the
 * house program runs house lighting, so the chip is the program's: it shows
 * the program's mode (GET /api/house-program), a tap opens the program's
 * own page, and the hold and double tap switch the program on or off
 * (useToggleHouseProgram). The gestures are the same; only what they reach
 * changes, and today's house lighting is never switched from there. */
import { useCallback, useEffect, useRef } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import Icon from './Icon';
import InfoTip from './InfoTip';
import { housePageUrl } from '../house/houseProgramPage';
import { chipLine, programChipLine } from '../house/houseSummary';
import type { LightingStatus } from '../house/types';
import { useHoldToConfirm } from '../lib/useHoldToConfirm';
import {
  useEngineStatus, useHouseProgram, useLightSystem, useToggleHouseEnabled, useToggleHouseProgram,
} from '../queries';
import {
  classifyTap, DOUBLE_TAP_MS, holdTooltip, isBrowserOwnedClick,
  resolveEnabledFromResponse, shouldNavigateOnClick, shouldNavigateOnKeyUp,
  toggleErrorMessage, toggleResultMessage,
} from './modeChipHold';
import { useToast } from './Toast';

/** THE HOLD RING SITS OUTSIDE THE BUTTON (design-fidelity pass,
 * 2026-10-14 — the approved mockup's own `.sp .house .holdring`, `inset:
 * -4px`): "so holding moves nothing" (audit B1). It used to be a 16px
 * circle drawn INSIDE the 34px chip, next to the icon, which both shrank
 * the glyph's room and read as a second control. It is now a rounded-rect
 * stroke tracing the button's own 36px outline, 4px outside it, with
 * `pathLength=100` so one `stroke-dashoffset` number IS the percentage —
 * the mockup's own trick, and simpler than a circumference calculation. */
const RING_INSET = 4;
const RING_BOX = 36 + RING_INSET * 2;
const HOLD_MS = 1000;

export default function ModeChip() {
  const { data } = useEngineStatus();
  const lighting = (data as { lighting?: LightingStatus } | undefined)?.lighting;
  const onNew = useLightSystem() === 'new';
  const { data: program } = useHouseProgram(onNew);
  const pageUrl = onNew ? housePageUrl(program) : null;
  const { text, tone, title } = onNew ? programChipLine(program) : chipLine(lighting);
  const navigate = useNavigate();
  const toast = useToast();
  const toggleToday = useToggleHouseEnabled();
  const toggleProgram = useToggleHouseProgram();
  const toggleEnabled = onNew ? toggleProgram : toggleToday;
  const openHouse = useCallback(() => {
    if (pageUrl) window.location.assign(pageUrl);
    else navigate('/house');
  }, [navigate, pageUrl]);
  const what = onNew ? 'the house program' : 'house lighting';
  const firedRef = useRef(false);
  // THE DOUBLE TAP: when the last tap landed, and the deferred navigation
  // it armed. Both are cleared the moment either gesture resolves.
  const lastTapRef = useRef<number | null>(null);
  const navTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearPendingTap = useCallback(() => {
    if (navTimerRef.current !== null) {
      clearTimeout(navTimerRef.current);
      navTimerRef.current = null;
    }
    lastTapRef.current = null;
  }, []);

  // A pending navigation must never fire after the chip is gone.
  useEffect(() => clearPendingTap, [clearPendingTap]);

  const runToggle = useCallback(() => {
    toggleEnabled.mutate(undefined, {
      onSuccess: (res) => toast(toggleResultMessage(resolveEnabledFromResponse(res), onNew), 'success'),
      onError: (e) => toast(toggleErrorMessage((e as Error).message, onNew), 'error'),
    });
  }, [onNew, toast, toggleEnabled]);

  const doToggle = () => {
    // The HOLD path only: `firedRef` tells the trailing click to be
    // swallowed. The double-tap path has no trailing click to swallow —
    // it IS the click — so it calls `runToggle` directly.
    firedRef.current = true;
    clearPendingTap();
    runToggle();
  };

  const { progress, pressing, justReleasedEarly, bind } = useHoldToConfirm(HOLD_MS, doToggle);

  const musicHasTheRoom = tone === 'music';

  // One set of handlers for either element: today's chip is an in-app
  // Link to /house, the new system's an anchor to the program's own page,
  // so a middle or modifier click opens the page the tap would.
  const handlers = {
    className: 'mode-chip-link',
    title: holdTooltip(title, what),
    'aria-label': `House: ${text}. ${holdTooltip(
      onNew ? 'Tap to open the house page, double tap or hold to turn the house program on/off'
        : 'Tap to open House, double tap or hold to turn house lighting on/off', what)}`,
    ...bind,
    onPointerDown: (e: React.PointerEvent) => {
      firedRef.current = false;
      bind.onPointerDown(e);
    },
    onKeyDown: (e: React.KeyboardEvent) => {
      if (!e.repeat && (e.key === 'Enter' || e.key === ' ')) firedRef.current = false;
      bind.onKeyDown(e);
    },
    onKeyUp: (e: React.KeyboardEvent) => {
      bind.onKeyUp(e);
      // The keyboard navigates straight away (see the header comment):
      // no deferral, no double-Enter gesture.
      if (shouldNavigateOnKeyUp(e.key, firedRef.current)) {
        clearPendingTap();
        openHouse();
      }
      firedRef.current = false;
    },
    onClickCapture: (e: React.MouseEvent) => {
      const holdJustFired = firedRef.current;
      firedRef.current = false;
      if (!shouldNavigateOnClick(holdJustFired)) {
        // A completed hold already toggled: swallow its trailing click
        // and let no tap stay armed from before it.
        e.preventDefault();
        e.stopPropagation();
        clearPendingTap();
        return;
      }
      if (isBrowserOwnedClick(e)) {
        // Open in a new tab/window — the browser's, not ours.
        clearPendingTap();
        return;
      }
      // Every ordinary tap is ours: the link never navigates by itself,
      // because the FIRST tap of a double tap must not navigate.
      e.preventDefault();
      e.stopPropagation();
      const now = Date.now();
      if (classifyTap(lastTapRef.current, now) === 'second') {
        clearPendingTap();
        runToggle();
        return;
      }
      clearPendingTap();
      lastTapRef.current = now;
      navTimerRef.current = setTimeout(() => {
        navTimerRef.current = null;
        lastTapRef.current = null;
        openHouse();
      }, DOUBLE_TAP_MS);
    },
  };

  const face = (
    <>
      <Icon name="home" size={18} />
      {/* The ♪ BADGE the mockup draws on the corner while music has the
        * room (audit B1) — drawn, never the Unicode character. */}
      {musicHasTheRoom && (
        <span className="mode-chip-music-badge" aria-hidden>
          <Icon name="note" size={9} />
        </span>
      )}
      {pressing && (
        <svg
          className="mode-chip-hold-ring"
          viewBox={`0 0 ${RING_BOX} ${RING_BOX}`}
          aria-hidden="true"
        >
          <rect
            x={1.5} y={1.5} width={RING_BOX - 3} height={RING_BOX - 3} rx={11}
            fill="none" stroke="currentColor" strokeWidth={3}
            pathLength={100} strokeDasharray={100}
            strokeDashoffset={100 - progress * 100}
          />
        </svg>
      )}
    </>
  );

  return (
    <InfoTip
      className={`mode-chip mode-chip-${tone}`}
      topic="house-chip"
      text={onNew
        ? "Shows the house program's mode while the new system holds the lights. Tap to open the house page; double tap, or hold ~1s, to turn the house program on/off."
        : 'Lit while a house mode drives the room, with a ♪ badge while music has it, dim when house lighting is off. Tap to open House; double tap, or hold ~1s, to turn house lighting on/off.'}
    >
      {pageUrl
        ? <a href={pageUrl} {...handlers}>{face}</a>
        : <Link to="/house" {...handlers}>{face}</Link>}
      {/* `justReleasedEarly` is still read so a short tap's own feedback
        * stays in the accessible name rather than popping a text hint
        * under the bar (the mockup has no such hint — audit B1). */}
      <span className="sr-only" role="status">
        {pressing ? `Keep holding to switch ${what}`
          : justReleasedEarly ? `Double tap or hold to turn ${what} on/off` : ''}
      </span>
    </InfoTip>
  );
}
