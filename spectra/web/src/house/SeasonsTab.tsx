/** HOUSE SEASONS (/house?tab=seasons) — the dated overlays on his resting
 * modes (spectra/services/seasons.py is the binding statement;
 * spectra/models/season.py the shape).
 *
 * A SEASON changes what a mode LOOKS like; it never changes which mode is
 * set, and it never writes the mode — so turning one off restores his
 * authored look exactly, because nothing ever changed it. That is the one
 * thing this page has to make obvious, and it is why the editor shows the
 * overlay beside the words "his own stands" rather than as a plain form.
 *
 * Same two-column shape as the Modes tab (HousePage.tsx): left, his
 * seasons with the dates each resolves to and a press to turn one on;
 * right, the chosen season — one card per mode it overlays, the automatic
 * dates, and the notes. A season is not a property of one mode, so it
 * cannot live in the mode editor without being authored once per mode.
 *
 * Deliberately NOT here: deleting a season is a button, and it is; but
 * nothing on this page writes a house mode, and the forbidden fields
 * (music, music_hue, ha_aliases, transitions) have no control at all —
 * the API refuses them by name too (spectra/api/house.py's
 * validate_season), so this is a fence in two places. */
import { useCallback, useEffect, useState } from 'react';
import { apiDel, apiGet, apiPost } from '../api/client';
import HelpLink from '../help/HelpLink';
import PowerButton from '../components/PowerButton';
import { useToast } from '../components/Toast';
import { useScenes, useSpotColorSets } from '../queries';
import { anchorWords, blankOverlay, blankSeason, overlaySummary } from './houseSummary';
import type {
  ColorPick, DateAnchor, HouseMode, ModeOverlay, PoolMix, ScenePick, Season,
  SeasonRow, SeasonsResponse, SetSeasonResponse,
} from './types';

const NEW_ID = '__new__';
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep',
  'Oct', 'Nov', 'Dec'];

function clone<T>(v: T): T {
  return JSON.parse(JSON.stringify(v)) as T;
}

function num(v: string): number | null {
  return v === '' ? null : Number(v);
}

export default function SeasonsTab({ modes, onChanged }: {
  modes: HouseMode[];
  onChanged: () => void | Promise<void>;
}) {
  const toast = useToast();
  const [lib, setLib] = useState<SeasonsResponse | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState<Season | null>(null);
  const [dirty, setDirty] = useState(false);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const r = await apiGet<SeasonsResponse>('/house/seasons');
    setLib(r);
    return r;
  }, []);

  useEffect(() => {
    void reload()
      .then((r) => setSelected((s) => s ?? r.active_season_id ?? r.seasons[0]?.id ?? null))
      .catch((e) => toast(String(e), 'error'));
  }, [reload, toast]);

  useEffect(() => {
    if (selected === NEW_ID) return;
    const s = lib?.seasons.find((x) => x.id === selected);
    setDraft(s ? clone(s) : null);
    setDirty(false);
    setWarnings([]);
  }, [selected, lib]);

  const edit = (fn: (d: Season) => void) => {
    setDraft((d) => {
      if (!d) return d;
      const next = clone(d);
      fn(next);
      return next;
    });
    setDirty(true);
  };

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    try {
      const r = await apiPost<{ season: Season; warnings: string[] }>(
        '/house/seasons', draft);
      setWarnings(r.warnings);
      const lib2 = await reload();
      setSelected(r.season.id ?? null);
      setDraft(clone(lib2.seasons.find((s) => s.id === r.season.id) ?? r.season));
      setDirty(false);
      await onChanged();
      toast(`Saved ${r.season.name}`, 'success');
    } catch (e) {
      toast(String(e), 'error');
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!draft?.id
      || !window.confirm(`Delete the season "${draft.name}"? Your modes are not `
        + 'touched either way — they never were.')) return;
    setBusy(true);
    try {
      await apiDel(`/house/seasons/${draft.id}`);
      const r = await reload();
      setSelected(r.seasons[0]?.id ?? null);
      await onChanged();
    } catch (e) {
      toast(String(e), 'error');
    } finally {
      setBusy(false);
    }
  };

  const turnOn = async (seasonId: string | null) => {
    setBusy(true);
    try {
      const body = seasonId
        ? { season: seasonId, source: 'spectra' }
        : { clear: true, source: 'spectra' };
      const r = await apiPost<SetSeasonResponse>('/house/season', body);
      toast(seasonId ? `${r.season ?? 'Season'}: ${r.status}` : 'Season cleared',
        'success');
      await reload();
      await onChanged();
    } catch (e) {
      toast(String(e), 'error');
    } finally {
      setBusy(false);
    }
  };

  const setDates = async (on: boolean) => {
    setBusy(true);
    try {
      await apiPost<SetSeasonResponse>('/house/season', { auto: on });
      toast(on ? 'Season dates on' : 'Season dates off', 'success');
      await reload();
      await onChanged();
    } catch (e) {
      toast(String(e), 'error');
    } finally {
      setBusy(false);
    }
  };

  const rows: SeasonRow[] = lib?.summary ?? [];
  const active = lib?.active_season_id ?? null;

  return (
    <div className="house-layout">
      <div className="card house-modes">
        <div className="house-modes-head">
          <strong>Seasons</strong> <HelpLink topic="house-seasons" />
          <button onClick={() => {
            if (dirty && !window.confirm('Discard unsaved changes?')) return;
            setSelected(NEW_ID);
            setDraft(blankSeason('New season'));
            setDirty(true);
          }}>+ New</button>
        </div>

        {lib && (
          <p className="house-season-dates">
            <PowerButton on={lib.auto_enabled} onChange={(on) => void setDates(on)}
              ariaLabel="season dates"
              title={lib.auto_enabled
                ? 'The season dates are ON — a season comes and goes by its own calendar. Press to turn them off.'
                : 'The season dates are OFF — a season changes only when someone picks one. Press to turn them on.'} />
            {' '}Season dates {lib.auto_enabled ? 'on' : 'off'}
            {' '}<HelpLink topic="house-season-dates" />
          </p>
        )}

        {lib && lib.seasons.length === 0 && (
          <p className="muted">
            No seasons yet. A season needs a colour pool (or a scene pool) on at
            least one mode to change anything.
          </p>
        )}

        <ul>
          {rows.map((row) => (
            <li key={row.id}>
              <button className={row.id === selected ? 'active' : ''} onClick={() => {
                if (dirty && !window.confirm('Discard unsaved changes?')) return;
                setSelected(row.id);
              }}>
                {row.id === active && <span className="house-now-dot" title="The season that is on">● </span>}
                {row.name}
                <span className="muted">
                  {' · '}
                  {row.windows.length ? row.windows.join('; ')
                    : 'no dates — by hand or by Home Assistant'}
                </span>
                {row.in_window && row.id !== active && (
                  <span className="muted"> · in its dates now</span>
                )}
              </button>
              <button className="house-switch" disabled={busy}
                onClick={() => void turnOn(row.id === active ? null : row.id)}
                title={row.id === active
                  ? 'Take the house out of this season — your modes come back exactly as you authored them'
                  : 'Put the house in this season now. It holds until the season dates next say something different.'}>
                {row.id === active ? 'Turn off' : 'Turn on'}
              </button>
            </li>
          ))}
        </ul>
      </div>

      <div className="card house-editor">
        {!draft && <p className="muted">Choose a season, or make a new one.</p>}
        {draft && (
          <SeasonEditor draft={draft} edit={edit} modes={modes} dirty={dirty}
            busy={busy} warnings={warnings} onSave={() => void save()}
            onDelete={() => void remove()} />
        )}
      </div>
    </div>
  );
}

function SeasonEditor({ draft, edit, modes, dirty, busy, warnings, onSave, onDelete }: {
  draft: Season; edit: (fn: (d: Season) => void) => void; modes: HouseMode[];
  dirty: boolean; busy: boolean; warnings: string[];
  onSave: () => void; onDelete: () => void;
}) {
  const scenes = useScenes().data ?? [];
  const colorSets = useSpotColorSets().data ?? [];
  const overlaid = Object.keys(draft.modes);
  const spare = modes.map((m) => m.name)
    .filter((n) => !overlaid.some((o) => o.toLowerCase() === n.toLowerCase()));

  return (
    <>
      <div className="house-editor-head">
        <input value={draft.name} aria-label="Season name"
          onChange={(e) => edit((d) => { d.name = e.target.value; })} />
        <button disabled={!dirty || busy} onClick={onSave}>Save</button>
        {draft.id && <button disabled={busy} onClick={onDelete}>Delete</button>}
      </div>
      {warnings.map((w) => <p key={w} className="house-problem">⚠ {w}</p>)}

      <p className="muted house-season-promise">
        A season changes what these modes <b>look like</b>. It never changes which
        mode is set, and it never writes the mode — turning it off brings your own
        scenes, colours and fixture settings straight back.
        {' '}<HelpLink topic="house-seasons" />
      </p>

      <div className="house-section">
        <strong>Automatic dates</strong> <HelpLink topic="house-season-dates" />
        <label>
          <input type="checkbox" checked={draft.auto}
            onChange={(e) => edit((d) => { d.auto = e.target.checked; })} />
          {' '}Let the dates turn this season on
        </label>
        {!draft.auto && (
          <p className="muted house-season-hint">
            Off: this season is turned on by hand, by Sonic, or by Home Assistant
            (<code>POST /api/house/season</code>). That is how Hanukkah and Winter
            ship — one has no computable calendar, the other follows the weather.
          </p>
        )}
        {draft.windows.map((w, i) => (
          <div key={i} className="house-season-window">
            <AnchorEditor label="From" anchor={w.start}
              onChange={(fn) => edit((d) => fn(d.windows[i].start))} />
            <AnchorEditor label="To" anchor={w.end}
              onChange={(fn) => edit((d) => fn(d.windows[i].end))} />
            <span className="muted">
              {anchorWords(w.start)} → {anchorWords(w.end)}
            </span>
            <button onClick={() => edit((d) => { d.windows.splice(i, 1); })}>
              Remove
            </button>
          </div>
        ))}
        <button onClick={() => edit((d) => {
          d.windows.push({
            start: { kind: 'fixed', month: 12, day: 1, weekday: null, n: null, offset_days: 0 },
            end: { kind: 'fixed', month: 12, day: 31, weekday: null, n: null, offset_days: 0 },
          });
          d.auto = true;
        })}>+ Date range</button>
        <label className="house-season-priority">
          Priority
          <input type="number" value={draft.priority} min={-100} max={100}
            onChange={(e) => edit((d) => { d.priority = Number(e.target.value) || 0; })} />
          <span className="muted house-season-hint">
            Two seasons can claim one day. The narrower window wins unless a
            priority says otherwise — leave it at 0 unless you mean to override.
          </span>
        </label>
      </div>

      {overlaid.map((name) => (
        <OverlayCard key={name} name={name} overlay={draft.modes[name]}
          mode={modes.find((m) => m.name.toLowerCase() === name.toLowerCase())}
          scenes={scenes} colorSets={colorSets}
          edit={(fn) => edit((d) => fn(d.modes[name]))}
          onRemove={() => edit((d) => { delete d.modes[name]; })} />
      ))}

      {spare.length > 0 && (
        <div className="house-section">
          <strong>Add a mode</strong>
          <p className="muted house-season-hint">
            Night light and Away are usually left out: one runs while the house
            is asleep, the other switches everything off.
          </p>
          {spare.map((n) => (
            <button key={n} onClick={() => edit((d) => { d.modes[n] = blankOverlay(); })}>
              + {n}
            </button>
          ))}
        </div>
      )}

      <div className="house-section">
        <strong>Notes</strong>
        <textarea value={draft.notes} rows={2}
          onChange={(e) => edit((d) => { d.notes = e.target.value; })} />
      </div>
    </>
  );
}

function AnchorEditor({ label, anchor, onChange }: {
  label: string; anchor: DateAnchor;
  onChange: (fn: (a: DateAnchor) => void) => void;
}) {
  return (
    <span className="house-anchor">
      <span className="muted house-season-hint">{label}</span>
      <select value={anchor.kind}
        onChange={(e) => onChange((a) => {
          a.kind = e.target.value as DateAnchor['kind'];
          if (a.kind === 'fixed') { a.month ??= 1; a.day ??= 1; }
          if (a.kind === 'nth_weekday') { a.month ??= 11; a.weekday ??= 3; a.n ??= 4; }
        })}>
        <option value="fixed">a date</option>
        <option value="nth_weekday">an nth weekday</option>
        <option value="easter">Easter</option>
      </select>
      {anchor.kind !== 'easter' && (
        <select value={anchor.month ?? 1}
          onChange={(e) => onChange((a) => { a.month = Number(e.target.value); })}
          aria-label={`${label} month`}>
          {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
        </select>
      )}
      {anchor.kind === 'fixed' && (
        <input type="number" min={1} max={31} value={anchor.day ?? 1}
          aria-label={`${label} day`}
          onChange={(e) => onChange((a) => { a.day = Number(e.target.value); })} />
      )}
      {anchor.kind === 'nth_weekday' && (
        <>
          <select value={anchor.n ?? 1} aria-label={`${label} which`}
            onChange={(e) => onChange((a) => { a.n = Number(e.target.value); })}>
            {[1, 2, 3, 4, 5, -1, -2].map((n) => (
              <option key={n} value={n}>{n > 0 ? `#${n}` : `${-n} from the end`}</option>
            ))}
          </select>
          <select value={anchor.weekday ?? 0} aria-label={`${label} weekday`}
            onChange={(e) => onChange((a) => { a.weekday = Number(e.target.value); })}>
            {WEEKDAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}
          </select>
        </>
      )}
      <input type="number" min={-60} max={60} value={anchor.offset_days}
        aria-label={`${label} day offset`}
        onChange={(e) => onChange((a) => { a.offset_days = Number(e.target.value) || 0; })} />
      <span className="muted house-season-hint">days</span>
    </span>
  );
}

function OverlayCard({ name, overlay, mode, scenes, colorSets, edit, onRemove }: {
  name: string; overlay: ModeOverlay; mode: HouseMode | undefined;
  scenes: { id: string; name: string }[];
  colorSets: { id: string; name: string }[];
  edit: (fn: (o: ModeOverlay) => void) => void; onRemove: () => void;
}) {
  return (
    <div className="house-section house-overlay-card">
      <div className="house-overlay-head">
        <strong>{name}</strong>
        {!mode && <span className="house-problem"> ⚠ no mode is called this</span>}
        <span className="muted"> · {overlaySummary(overlay)}</span>
        <button onClick={onRemove}>Remove</button>
      </div>

      <PoolEditor label="Scenes" items={scenes} mix={overlay.mix}
        picks={overlay.scenes?.map((p) => p.scene_id) ?? null}
        hisCount={mode?.scenes.length ?? 0}
        onChange={(ids) => edit((o) => {
          o.scenes = ids === null ? null
            : ids.map((id) => ({ scene_id: id, weight: 1 } as ScenePick));
        })} />

      <PoolEditor label="Colours" items={colorSets} mix={overlay.mix}
        picks={overlay.color_sets?.map((p) => p.card_id) ?? null}
        hisCount={mode?.color_sets.length ?? 0}
        onChange={(ids) => edit((o) => {
          o.color_sets = ids === null ? null
            : ids.map((id) => ({ card_id: id, weight: 1 } as ColorPick));
        })} />

      <label className="house-overlay-mix">
        How the pools meet this mode&apos;s own
        <select value={overlay.mix}
          onChange={(e) => edit((o) => { o.mix = e.target.value as PoolMix; })}>
          <option value="replace">replace them while the season is on</option>
          <option value="add">add to them</option>
        </select>
      </label>

      <label className="house-overlay-flow">
        Colour re-roll every
        <input type="number" min={0} max={1440} step={0.5}
          value={overlay.flow?.reroll_every_min ?? ''} placeholder="his own"
          onChange={(e) => edit((o) => {
            const v = num(e.target.value);
            if (v === null && o.flow) { o.flow.reroll_every_min = null; return; }
            o.flow = {
              scene_every_min: null, journey_deg_per_min: null, intensity: null,
              colour_change: null, reroll_fade_s: null,
              ...(o.flow ?? {}), reroll_every_min: v,
            };
          })} />
        min
        <span className="muted house-season-hint">
          Blank keeps this mode&apos;s own {mode ? `${mode.flow.reroll_every_min} min` : 'setting'}.
        </span>
      </label>
    </div>
  );
}

/** A pool is three states, not two: HIS (null — the season leaves it alone),
 * or a list the season shows instead of / as well as his. The "his own
 * stands" row is what makes that visible rather than looking like an empty
 * list the season is imposing. An EMPTY season list means something
 * different per `mix`: under "replace" the season shows nothing here;
 * under "add" it is a no-op, since it adds nothing to his own pool. */
function PoolEditor({ label, items, picks, hisCount, mix, onChange }: {
  label: string; items: { id: string; name: string }[];
  picks: string[] | null; hisCount: number; mix: PoolMix;
  onChange: (ids: string[] | null) => void;
}) {
  const byId = new Map(items.map((i) => [i.id, i.name]));
  return (
    <div className="house-overlay-pool">
      <span className="house-overlay-pool-head">{label}</span>
      <label>
        <input type="radio" checked={picks === null} onChange={() => onChange(null)} />
        {' '}this mode&apos;s own
        <span className="muted"> ({hisCount || 'none'})</span>
      </label>
      <label>
        <input type="radio" checked={picks !== null}
          onChange={() => onChange(picks ?? [])} />
        {' '}the season&apos;s
      </label>
      {picks !== null && (
        <>
          <ul>
            {picks.map((id, i) => (
              <li key={`${id}-${i}`}>
                {byId.get(id) ?? id}
                <button onClick={() => onChange(picks.filter((_, j) => j !== i))}>
                  ×
                </button>
              </li>
            ))}
            {picks.length === 0 && (
              <li className="muted">
                {mix === 'replace'
                  ? 'nothing chosen — the season would show nothing here'
                  : 'nothing chosen — adds nothing to this mode’s own'}
              </li>
            )}
          </ul>
          <select value="" aria-label={`Add to ${label}`}
            onChange={(e) => {
              if (e.target.value) onChange([...picks, e.target.value]);
            }}>
            <option value="">Add…</option>
            {items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
          </select>
        </>
      )}
    </div>
  );
}
