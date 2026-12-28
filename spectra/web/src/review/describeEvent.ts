/** Human labels for a show-log event, read off the same `detail` shape
 * each fire_history choke point already stamps (see fire_history.py's
 * record_fire call sites) — no extra lookups needed. */
import type { ReviewEventItem } from '../types';

const BUCKET_LABEL: Record<ReviewEventItem['bucket'], string> = {
  scenes: 'Scene',
  responses: 'Response',
  color_sets: 'Colour set',
  triggers: 'Trigger',
  deferred: 'Deferred (dwell)',
  watchdog: 'Watchdog',
  show: 'Light Show',
  absorb: 'Absorb Music',
};

export const BUCKET_COLOR: Record<ReviewEventItem['bucket'], string> = {
  scenes: '#a855f7',
  responses: '#f59e0b',
  color_sets: '#14b8a6',
  triggers: '#60a5fa',
  deferred: '#94a3b8',
  watchdog: '#64748b',
  show: '#f472b6',
  absorb: '#38bdf8',
};

/** engine._response_gate/_update_gate's refusal words, as a reader says them.
 * An unlisted reason is shown verbatim rather than guessed at. */
const KIND_BATCH_SKIP_REASON: Record<string, string> = {
  preview: 'a Preview held the room',
  absorb: 'Absorb Music held the lights',
  scene_change_mode: 'scene-change mode closed',
};

const SELECT_COLOR_SET_KEY = 'select_color_set:';

/** What a house mode kept from changing, by the key each writer of a
 * house_mode put-off uses: the scene's id (scene_sequencer.fire_scene_by_id),
 * analysed_colour, drop_colour and lyric_word (engine.py) and
 * select_color_set:<set id> (trigger_engine). An unknown key is shown
 * verbatim rather than guessed at. */
function housePutOffWhat(key: string, d: Record<string, unknown>): string {
  if (key === 'analysed_colour') return 'the analysed moment\'s colour change';
  if (key === 'drop_colour') {
    return d.moment === 'pre_drop' ? 'the drop colour change at its pre-drop' : 'the drop colour change';
  }
  if (key === 'lyric_word') return `the colour of the word "${(d.phrase as string | undefined) ?? '?'}"`;
  if (key.startsWith(SELECT_COLOR_SET_KEY)) {
    const set = (d.set_id as string | undefined) ?? key.slice(SELECT_COLOR_SET_KEY.length);
    return `a colour trigger (set ${set})`;
  }
  const scene = d.scene_name as string | undefined;
  return scene ? `the scene change to ${scene}` : key;
}

/** THE DROP COLOUR CHANGE (spectra/services/drop_colour.py): why a drop's
 * colour did not change — the hold the record names, as a reader says it.
 * An unlisted word is shown verbatim rather than guessed at. */
const DROP_COLOUR_HOLD: Record<string, string> = {
  force_color: 'Force Colour holds the colours',
  gradient_drift: 'the 2D gradient made its own drop change',
  house_mode: 'a house mode keeps its own look',
  preview: 'a Preview held the room',
  absorb: 'Absorb Music held the lights',
  paused: 'the room is paused',
  dinner_party: 'Dinner Party holds the room',
  ambient: 'Hue Hold holds the room',
  scene_change_mode: 'scene-change mode closed',
};

/** Why a matched word landed no colour. */
const WORD_STOPPED: Record<string, string> = {
  scene_disallows: 'the scene does not allow its colours',
  not_in_selector: 'none of its colours are in the colour selector',
  cannot_carry: 'that event cannot carry colour',
  kept_current: 'its colour is already showing',
  no_active_scene: 'no scene is showing',
  selector_unconfigured: 'no colour sets are configured',
  held: 'the room is held',
  unwired: 'not wired',
  error: 'it failed',
};

/** WORD SHAPES (W2.3): why nothing in the room drew a shape
 * (`lyric_events.SHAPE_NOTHING_DREW`, logged as `nothing_drew` on a
 * `lyric:shape` row), as a reader says it. An unlisted reason is shown
 * verbatim rather than guessed at. */
const SHAPE_NOTHING_DREW: Record<string, string> = {
  no_class: 'the scene showing has no Words band for it',
  no_band: 'no Words band reached its Energy',
  no_active_scene: 'no scene was showing',
};

/** ...and what held it instead: `held_for` on the same row, which names a
 * phase (P3 A's charge / lull / drop, with the armed one in `reason`) or
 * one of the room-wide holds a colour word meets too. */
function shapeHeldWords(heldFor: string | undefined, reason: string | undefined): string {
  if (!heldFor) return 'it was held';
  if (heldFor === 'phase') return `a ${reason ?? 'phase'} was armed`;
  const known = DROP_COLOUR_HOLD[heldFor];
  if (known) return known;
  return reason ? `${heldFor} (${reason})` : heldFor;
}

/** A `lyric:shape` row, in one sentence: the word, the shape, and what
 * became of it. `trigger_engine._fire_lyric_shape` writes the detail. */
function describeShapeWord(d: Record<string, unknown>): string {
  const phrase = `"${(d.phrase as string | undefined) ?? '?'}"`;
  const shape = (d.shape as string | undefined) ?? 'shape';
  const result = d.result as string | undefined;
  const form = d.told_form_s as number | undefined;
  const over = form != null ? `, formed over ${form.toFixed(2)}s` : '';
  if (result === 'applied') return `Word ${phrase}: drew the ${shape}${over}`;
  if (result === 'fell_back_to_colour') {
    // The one race the plan cannot see: the showing scene changed inside
    // the replan window, so the word took the colour path instead.
    const why = (d.nothing_drew as string | undefined) ?? '';
    const because = SHAPE_NOTHING_DREW[why] ?? why ?? 'nothing could draw it';
    const set = (d.set_name as string | undefined) ?? (d.set_id as string | undefined);
    const colour = d.colour === 'jumped'
      ? `its colour${set ? ` (${set})` : ''} instead`
      : `and its colour did not land either (${shapeHeldWords(d.held_for as string | undefined,
        d.reason as string | undefined)})`;
    return `Word ${phrase}: ${because}, so the ${shape} was skipped — ${colour}`;
  }
  if (d.nothing_drew) {
    const why = d.nothing_drew as string;
    const because = SHAPE_NOTHING_DREW[why] ?? why;
    return `Word ${phrase}: the ${shape} did not draw (${because}),`
      + ' and it reaches no colour set to show instead';
  }
  if (result === 'held') {
    return `Word ${phrase}: the ${shape} did not draw (`
      + `${shapeHeldWords(d.held_for as string | undefined, d.reason as string | undefined)})`;
  }
  return `Word ${phrase}: the ${shape} did not draw (${result ?? 'unknown'})`;
}

/** ...and why the set it landed was the one picked (the pick's rung). */
const DROP_COLOUR_RUNG: Record<string, string> = {
  band: '',
  no_hue_yet: '',
  to_rainbow: ', a rainbow',
  from_rainbow: ', from a rainbow',
  rainbow_only: ', rainbow to rainbow (nothing else allowed)',
  pinned_group: ', the pinned group\'s next set',
};

/** RoomControlState.drop_colour_spread_deg's default — only for an entry
 * written before the brief carried the spread its pick used. */
const DEFAULT_DROP_COLOUR_SPREAD_DEG = 30;

/** The rung as a reader says it. "None in the band" names the band the pick
 * actually used (the entry's spread_deg either side of 180), never a fixed
 * range: the spread is his setting. */
function dropColourWhy(c: Record<string, unknown>): string {
  const rung = c.rung as string | undefined;
  if (!rung) return '';
  if (rung === 'widest_available') {
    const spread = typeof c.spread_deg === 'number' && Number.isFinite(c.spread_deg)
      ? c.spread_deg : DEFAULT_DROP_COLOUR_SPREAD_DEG;
    return `, the farthest set allowed (none ${Math.round(180 - spread)}-${Math.round(180 + spread)}° away)`;
  }
  return DROP_COLOUR_RUNG[rung] ?? `, ${rung}`;
}

/** THE DROP COLOUR CHANGE's outcome as a drop's own entry carries it
 * (trigger_engine.drop_colour_brief): to which set, how far round the wheel
 * and why — or what held it. Empty when the entry has none. */
export function describeDropColour(c: Record<string, unknown> | undefined): string {
  if (!c) return '';
  const result = c.result as string | undefined;
  if (result === 'faded_at_pre_drop') {
    const inner = describeDropColour(c.pre_drop as Record<string, unknown> | undefined);
    return inner ? `${inner} (at its pre-drop)` : ' · colour already changed at its pre-drop';
  }
  if (result === 'jumped') {
    const to = (c.to_set_name as string | undefined) ?? (c.to_set_id as string | undefined) ?? 'a new set';
    const dist = c.distance_deg as number | undefined;
    const why = dropColourWhy(c);
    const how = c.moment === 'pre_drop' ? ', fading to the drop' : '';
    return ` · new colours: ${to}${dist != null ? ` (${Math.round(dist)}° away)` : ''}${why}${how}`;
  }
  if (result === 'held') {
    const held = (c.held_for as string | undefined) ?? 'held';
    return ` · colours held (${DROP_COLOUR_HOLD[held] ?? held})`;
  }
  if (result === 'kept_current') return ' · colours kept (no other set allowed)';
  if (result === 'off') return '';
  return result ? ` · colour change: ${result}` : '';
}

const PRE_DROP_REASON: Record<string, string> = {
  kind_off: 'this scene has that kind off',
  gap_below_min: 'shorter than this scene\'s window',
  gap_above_max: 'longer than this scene\'s window',
  too_soon_after_lull: 'too soon after its lull started',
  no_scene: 'no scene was showing',
  unknown_kind: 'an unknown kind',
  not_fired: 'its lull did not fire',
};

/** A lull's PRE-DROP verdict (spectra/services/pre_drop_play.py, the
 * show log's `pre_drop`), as a tail: whether it played and, if not, why. */
export function describePreDrop(v: Record<string, unknown> | undefined): string {
  if (!v) return '';
  const kind = v.kind === 'intro' ? 'vocal intro' : 'spike';
  const gap = v.gap_ms as number | undefined;
  if (v.plays) return ` · its ${kind} pre-drop plays${gap != null ? ` (${gap} ms before the drop)` : ''}`;
  const reason = v.reason as string | undefined;
  return ` · its ${kind} pre-drop does not play (${(reason && PRE_DROP_REASON[reason]) ?? reason ?? 'unknown'})`;
}

export function describeEvent(item: ReviewEventItem): string {
  const d = item.detail;
  switch (item.bucket) {
    case 'scenes': {
      const name = (d.scene_name as string | undefined) ?? item.key;
      const intensity = d.intensity as number | undefined;
      return `Scene: ${name}${intensity != null ? ` @ ⚡${intensity.toFixed(2)}` : ''}`;
    }
    case 'responses': {
      const cls = (d.event_class as string | undefined) ?? item.key;
      const intensity = d.intensity as number | undefined;
      return `Response: ${cls}${intensity != null ? ` @ ⚡${intensity.toFixed(2)}` : ''}`;
    }
    case 'color_sets': {
      const name = (d.set_name as string | undefined) ?? item.key;
      // via "analysed_cue": engine.fire_analysed_color_event — a generated
      // cue's colour jump on a song with no authored trigger.
      if (d.via === 'drop_colour') {
        // engine.fire_drop_colour_event: the drop colour change landed.
        const dist = d.distance_deg as number | undefined;
        const how = d.moment === 'pre_drop' ? ', faded across the pre-drop' : '';
        return `Colour set: ${name} (drop colour change${dist != null ? `, ${Math.round(dist)}° away` : ''}${how})`;
      }
      if (d.via === 'lyric_word') return `Colour set: ${name} (matched word)`;
      return `Colour set: ${name}${d.via === 'analysed_cue' ? ' (analysed moment)' : ''}`;
    }
    case 'triggers': {
      if (d.lyric && d.roll) {
        // THE ROLL (lyric_events.py): one row per play — its number and how
        // many of the song's matched words won it.
        const nWon = (d.n_won as number | undefined) ?? 0;
        const nWords = (d.n_words as number | undefined) ?? 0;
        const how = d.kept ? ', your kept roll' : d.restored ? ', carried on after a restart' : '';
        // WORD TEST MODE (2026-11-17): named on the row, because "22 of 22
        // played" is otherwise indistinguishable from a very lucky roll.
        const forced = d.test_mode ? ' — word test mode' : '';
        return `Words rolled for this play #${(d.tag as string | undefined) ?? '?'}: ${nWon} of ${nWords} play${how}${forced}`;
      }
      if (d.lyric && d.verdict === 'shape') {
        // WORD SHAPES (W0.3/W2.3): a `lyric:shape` row — the shape, the
        // result, and `nothing_drew` / `held_for` where there are any.
        return describeShapeWord(d);
      }
      if (d.lyric) {
        // WORD COLOURS (spectra/services/lyric_events.py): what a matched word
        // did in the show, or what stopped it.
        const phrase = `"${(d.phrase as string | undefined) ?? '?'}"`;
        const set = (d.set_name as string | undefined) ?? (d.set_id as string | undefined);
        const result = d.result as string | undefined;
        const landed = result === 'landed' || result === 'jumped';
        const heldFor = d.held_for as string | undefined;
        if (d.verdict === 'imprint') {
          const on = (d.event_label as string | undefined) ?? 'event';
          if (result === 'staggered') return `Word ${phrase}: colour rides on the ${on}'s staggered flare kind`;
          const stopped = (result && WORD_STOPPED[result]) ?? result ?? 'unknown';
          return landed ? `Word ${phrase}: gave its colour (${set}) to the ${on}`
            : `Word ${phrase}: no imprint on the ${on} (${stopped})`;
        }
        if (landed) {
          const how = d.momentary ? 'momentary' : 'held';
          return `Word ${phrase}: fired on its own, ${set ?? 'a colour'} (${how})`;
        }
        const stopped = (heldFor && (DROP_COLOUR_HOLD[heldFor] ?? heldFor))
          ?? (result && WORD_STOPPED[result]) ?? result ?? 'unknown';
        return `Word ${phrase}: did not fire (${stopped})`;
      }
      if (d.drop_sequence && d.member === 'switch') {
        // THE DROP-LED SCENE SWITCH (spectra/services/drop_switch.py): the
        // cut a drop sequence made, or why it did not.
        const to = (d.to_scene as string | undefined) ?? 'another scene';
        const when = d.at === 'drop' ? 'on the drop'
          : d.at === 'charge_flare' ? 'on a flare in the charge'
            : d.at === 'charge_flare_missed' ? 'at the next member (the flare never fired)'
              // THE FIREWORKS MELDS: Fireworks played its own drop first
              : d.at === 'after_drop' ? 'just after its own drop'
                : d.at === 'next_hit' ? 'on the next big bass hit after its own drop'
                  : d.at === 'deadline' ? 'at the deadline (no big hit came after its own drop)'
                    : d.at === 'before_next_sequence' ? 'as the next drop sequence began'
                      : 'at the charge';
        const res = d.result === 'switched' ? '' : ` — not cut (${(d.skipped as string | undefined) ?? d.result})`;
        return `Drop switched the scene to ${to}, a hard cut ${when}${res}`;
      }
      const colour = describeDropColour(d.drop_colour as Record<string, unknown> | undefined);
      if (d.member === 'pre_drop') {
        // THE DROP COLOUR CHANGE starting its fade on a pre-drop — a drop
        // sequence's, or (no drop_sequence) one of his own drops'.
        return `${d.drop_sequence ? 'Drop sequence' : 'Your drop'}: colour change at the pre-drop${colour}`;
      }
      const preDrop = describePreDrop(d.pre_drop as Record<string, unknown> | undefined);
      if (d.drop_sequence) {
        // A drop-sequence member (spectra/services/drop_firing.py) — the
        // ordinary charge/lull/drop response, not a stored trigger.
        const member = (d.member as string | undefined) ?? item.key.split(':')[1];
        const whose = d.his ? 'yours' : 'detected';
        const intensity = d.intensity as number | undefined;
        return `Drop sequence: ${member} (${whose})${intensity != null ? ` @ ⚡${intensity.toFixed(2)}` : ''}${preDrop}${colour}`;
      }
      if (d.analysed_flare) {
        // An unselected analysed transition fired as a flare
        // (spectra/services/analysed_flares.py) — not a stored trigger.
        return 'Analysed flare (a transition that did not make the cut)';
      }
      if (d.planned_scene_cue) {
        // A planned analysed scene change fired from the plan itself — the
        // song holds no stored generated cue (spectra/services/
        // analysed_flares.py, PLANNED SCENE CHANGES FIRE TOO).
        return 'Analysed scene change (planned, not a stored trigger)';
      }
      const kind = (d.action_kind as string | undefined) ?? item.key;
      const source = d.source as string | undefined;
      const snapGrid = d.snap_grid as string | undefined;
      const snapMoved = d.snap_moved_ms as number | undefined;
      const snapNote = snapGrid
        ? ` · moved to ${snapGrid} (${snapMoved != null && snapMoved >= 0 ? '+' : ''}${snapMoved ?? 0}ms)`
        : '';
      return `Trigger fired: ${kind}${source ? ` (${source})` : ''}${snapNote}${preDrop}${colour}`;
    }
    case 'deferred': {
      if (item.key === 'drop_window') {
        // trigger_engine held an analysed scene change or flare out of a
        // drop sequence's protected window (drop_firing.py).
        const what = (d.what as string | undefined) ?? 'analysed event';
        return `Kept clear of a drop sequence: ${what}${d.window_source === 'yours' ? ' (your own charge/lull/drop)' : ''}`;
      }
      if (item.key === 'kind_batch') {
        // A staggered flare-kind batch that woke to a refused show gate
        // (engine._run_kind_batch) — not a dwell hold, so it names its own
        // cause instead of borrowing the dwell wording below.
        const reason = d.reason as string | undefined;
        const why = (reason && KIND_BATCH_SKIP_REASON[reason]) ?? reason ?? 'unknown reason';
        const names = d.kind_names as string[] | undefined;
        const delay = d.delay_ms as number | undefined;
        return `Flare kinds skipped (${why}): ${names?.length ? names.join(', ') : item.key}${delay != null ? `, +${delay}ms` : ''}`;
      }
      if (d.reason === 'absorb') {
        // spectra/services/absorb_hold.py: an Absorb Music window kept the
        // lights still while it played songs nobody was hearing.
        const what = (d.scene_name as string | undefined)
          ?? (d.event_class as string | undefined) ?? item.key;
        return `Held for Absorb Music (the house is silent): ${what}`;
      }
      if (d.reason === 'house_mode') {
        // Matched on the reason, not the key: a scene change a house mode
        // puts off is keyed by the scene's id, as a dwell hold is.
        const why = d.detail as string | undefined;
        return `Held by the house mode: ${housePutOffWhat(item.key, d)}${why ? ` — ${why}` : ''}`;
      }
      if (d.reason === 'preview') {
        // scene_sequencer.fire_scene_by_id, the one writer. Its entry has no
        // seconds left: the hold lasts as long as the Preview is open.
        return `Held by a Preview: the scene change to ${(d.scene_name as string | undefined) ?? item.key}`;
      }
      const name = (d.scene_name as string | undefined) ?? item.key;
      const remaining = d.remaining_dwell_s as number | undefined;
      const result = d.update_result as string | undefined;
      return `Held (minimum dwell): ${name}${remaining != null ? `, ${remaining.toFixed(1)}s left` : ''}${result ? ` — update: ${result}` : ''}`;
    }
    case 'show': {
      // spectra/services/show_actions.py (each step a set ran, End show)
      // and show_arms.py (arm_armed / arm_fired / arm_missed / ...).
      const set = d.set as string | undefined;
      if (item.key.startsWith('arm_')) {
        const what = item.key.slice(4);
        const on = (d.on as string | undefined)?.replace('_', ' ');
        const reason = d.reason as string | undefined;
        return `Light Show: ${set ?? 'a set'} ${what}${on ? ` (on ${on})` : ''}${reason ? ` — ${reason}` : ''}`;
      }
      if (item.key === 'end_show') return 'Light Show: End show';
      const step = d.step as string | undefined;
      const detail = d.detail as string | undefined;
      return `Light Show: ${set ?? ''}${step ? ` · ${step}` : ''}${detail ? ` — ${detail}` : ''}`;
    }
    case 'absorb':
      return item.key === 'held'
        ? 'Absorb Music: the house went silent; the lights hold still'
        : 'Absorb Music: the house is back; the lights are free';
    default:
      return `${BUCKET_LABEL[item.bucket] ?? item.bucket}: ${item.key}`;
  }
}
