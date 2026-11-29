/** The Drops lane's controls (drop-detection plan, phase 2) — the two
 * thresholds the detector sorts its drops into tiers by, the energy floor,
 * and "Use as room default".
 *
 * THE FOUR-SONG TABLE THAT USED TO SIT HERE IS GONE (the Admiral,
 * 2026-11-29: "Retire the hand-trigger accuracy check"). It scored the
 * detector against his hand-placed drop triggers on Contra / Dopamine /
 * Pop Off / 100 Millones, which is the baseline he retired: the detector
 * is now measured against his own drop-sequence EDITS instead, offline and
 * on held-out songs (scripts/check_drop_training.py, data/drop-training/
 * report.md). Nothing replaced it on this page, because that measurement
 * is not a per-drag number.
 *
 * Shown only while a `drops` lane is selected in either A/B slot
 * (dropKnobs.ts::dropKnobsRelevant). Nothing here fires anything: the
 * thresholds tuned here decide which detections are confident, and only
 * those fire on their own (spectra/services/drop_firing.py). */
import HelpLink from '../../help/HelpLink';
import {
  DEFAULT_CONFIDENT_SCORE, DEFAULT_DROP_FLOOR, DEFAULT_SUGGESTED_SCORE,
  MAX_DROP_FLOOR, MAX_DROP_SCORE, MIN_DROP_FLOOR, MIN_DROP_SCORE,
  dropDefaultsDiffer,
} from '../dropKnobs';
import type { DropKnobValues } from '../dropKnobs';

function Slider({
  id, label, value, onChange, fallback, min, max,
}: {
  id: string; label: string; value: number; onChange: (v: number) => void; fallback: number;
  min: number; max: number;
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <label htmlFor={id} style={{ fontSize: 12, color: 'var(--text-muted)' }}>
        {label}: {value.toFixed(2)}
      </label>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={0.05}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        style={{ flex: 1, maxWidth: 180 }}
      />
      {Math.abs(value - fallback) > 1e-9 && (
        <button onClick={() => onChange(fallback)} style={{ fontSize: 11 }}>
          Reset ({fallback.toFixed(1)})
        </button>
      )}
    </div>
  );
}

export default function DropKnobsPanel({
  confident, suggested, floor, onConfidentChange, onSuggestedChange, onFloorChange,
  roomDefaults, onUseAsRoomDefault, useAsRoomDefaultPending,
}: {
  confident: number;
  suggested: number;
  floor: number;
  onConfidentChange: (v: number) => void;
  onSuggestedChange: (v: number) => void;
  onFloorChange: (v: number) => void;
  roomDefaults: DropKnobValues | null | undefined;
  onUseAsRoomDefault: () => void;
  useAsRoomDefaultPending: boolean;
}) {
  const differs = dropDefaultsDiffer({ confident, suggested, floor }, roomDefaults);
  return (
    <div style={{ marginBottom: 12 }}>
      <div style={{ fontSize: 12, color: 'var(--text-muted)', display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
        Drop thresholds <HelpLink topic="testbed-drops" title="The Drops lane" />
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16, marginBottom: 6 }}>
        <Slider id="testbed-drop-confident" label="Confident from" value={confident}
                onChange={onConfidentChange} fallback={DEFAULT_CONFIDENT_SCORE}
                min={MIN_DROP_SCORE} max={MAX_DROP_SCORE} />
        <Slider id="testbed-drop-suggested" label="Suggested from" value={suggested}
                onChange={onSuggestedChange} fallback={DEFAULT_SUGGESTED_SCORE}
                min={MIN_DROP_SCORE} max={MAX_DROP_SCORE} />
        <Slider id="testbed-drop-floor" label="Energy floor" value={floor}
                onChange={onFloorChange} fallback={DEFAULT_DROP_FLOOR}
                min={MIN_DROP_FLOOR} max={MAX_DROP_FLOOR} />
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 8 }}>
        <span style={{ fontSize: 11, color: 'var(--text-muted)' }}>
          Room's current settings:{' '}
          {roomDefaults ? (
            <span style={differs ? { color: 'var(--warn, #b45309)', fontWeight: 600 } : undefined}>
              confident {roomDefaults.confident.toFixed(2)} · suggested {roomDefaults.suggested.toFixed(2)}
              {' '}· energy floor {roomDefaults.floor.toFixed(2)}
            </span>
          ) : 'loading…'}
          {differs && ' — differs from the sliders above'}
        </span>
        <button
          onClick={onUseAsRoomDefault}
          disabled={useAsRoomDefaultPending || !differs}
          title={differs
            ? 'Write these settings as the room\'s own; each song is detected again the next time it plays'
            : 'The sliders already match the room\'s current settings'}
          style={{ fontSize: 11 }}
        >
          {useAsRoomDefaultPending ? 'Saving…' : 'Use as room default'}
        </button>
      </div>
    </div>
  );
}
