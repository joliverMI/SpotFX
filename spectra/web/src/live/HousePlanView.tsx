/** The Live view's HOUSE PLAN: the lights where they hang, seen from above.
 *
 * housePlan.ts decides where everything goes; this draws the house over the
 * stage, takes his presses and saves them. A change is shown at once, saved
 * in order, and reaches the house map later: until then it reads "waiting".
 *
 * The order sweeps move on the picture only (CSS, no write to any light, and
 * nothing per frame through React). */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useToast } from '../components/Toast';
import HelpLink from '../help/HelpLink';
import { putHousePlanChanges, undoHousePlan, useHousePlan } from '../queries';
import {
  alongRun, housePlanPositions, insidePolygon, noteAt, planLights, planViews, roomLabels, wallSegments,
} from './housePlan';
import type { HeightBand, HousePlanData, PlanLight, Point, Spot } from './housePlan';
import type { LiveLayout, StageFixture } from './positions';
import type { LiveStage } from './stage';
import { useLiveStageCanvas } from './useLiveStageCanvas';

const KEY = ['spectra-house-plan'];
const STEP_IN = 3;
const SWEEP_MS = 2600;
const UPRIGHT = 'wrapped around a tree';
const HEIGHTS: [HeightBand, string][] = [['low', 'Low'], ['middle', 'Middle'], ['high', 'High']];
const ARROWS: [string, number, number, string][] = [
  ['←', -STEP_IN, 0, 'west'], ['↑', 0, STEP_IN, 'north'], ['↓', 0, -STEP_IN, 'south'], ['→', STEP_IN, 0, 'east']];

const round = ([x, y]: Point): Point => [Math.round(x * 10) / 10, Math.round(y * 10) / 10];
const shift = (spot: Spot, dx: number, dy: number): Spot => ({
  ...spot,
  position: spot.position && round([spot.position[0] + dx, spot.position[1] + dy]),
  run: spot.run && spot.run.map(([x, y]) => round([x + dx, y + dy])),
});

type Sweep = { kind: 'east' | 'up'; n: number };

export default function HousePlanView({
  layout, live, smooth, forceCanvas, stageOut, onStale, notice, paused, onResume, onSettings,
}: {
  layout: LiveLayout | undefined;
  live: boolean;
  smooth: boolean;
  forceCanvas: boolean;
  /** Where the page's link meter finds this view's stage. */
  stageOut: React.MutableRefObject<LiveStage | null>;
  onStale: () => void;
  notice: string | null;
  paused: boolean;
  onResume: () => void;
  onSettings: (light: { deviceId: string }) => void;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const { data, error, refetch } = useHousePlan();
  const [viewId, setViewId] = useState('all');
  const [selected, setSelected] = useState<string | null>(null);
  const [solo, setSolo] = useState<string | null>(null);
  const [arrange, setArrange] = useState(false);
  const [moving, setMoving] = useState(false);
  const [queue, setQueue] = useState<{ ids: string[]; at: number } | null>(null);
  const [corners, setCorners] = useState<Point[] | null>(null);
  const [dragged, setDragged] = useState<{ id: string; spot: Spot } | null>(null);
  const [sweep, setSweep] = useState<Sweep | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);

  const all = useMemo(() => (layout && data ? planLights(layout, data) : null), [layout, data]);
  const lights = useMemo(
    () => (all?.lights ?? []).map((l) => (dragged?.id === l.id
      ? { ...l, spot: dragged.spot, suggestion: false } : l)),
    [all, dragged]);
  const map = data?.map ?? null;
  const views = useMemo(() => (map && all ? planViews(map, all.lights) : []), [map, all]);
  const view = views.find((v) => v.id === viewId) ?? views[0] ?? null;
  const plan = useMemo(
    () => (layout && map && view ? housePlanPositions(layout, map, lights, view) : null),
    [layout, map, view, lights]);
  const walls = useMemo(() => (map && view ? wallSegments(
    map.rooms.filter((r) => r.level === view.level), map.openings ?? []) : []), [map, view]);

  const { canvasRef, stageRef, mode } = useLiveStageCanvas({ plan, live, smooth, forceCanvas, onStale });
  useEffect(() => {
    stageOut.current = stageRef.current;
    return () => { stageOut.current = null; };
  }, [mode, stageOut, stageRef]);

  const soloFixture = plan?.fixtures.find((f) => f.key === solo && f.count) ?? null;
  useEffect(() => {
    stageRef.current?.setSolo(soloFixture
      ? { first: soloFixture.first, count: soloFixture.count } : null);
  }, [soloFixture, plan, mode, stageRef]);

  useEffect(() => {
    if (!sweep) return undefined;
    const timer = window.setTimeout(() => setSweep(null), SWEEP_MS + 600);
    return () => window.clearTimeout(timer);
  }, [sweep]);

  const byId = useMemo(() => new Map(lights.map((l) => [l.id, l])), [lights]);
  const unplaced = lights.filter((l) => !l.spot.on_plan);
  const suggested = lights.filter((l) => l.suggestion);
  const placed = lights.length - unplaced.length - suggested.length;
  const waiting = lights.filter((l) => l.waiting).length;
  const current = selected ? byId.get(selected) ?? null : null;
  const placing = queue ? byId.get(queue.ids[queue.at]) ?? null : null;

  /* ── saving ── */

  // Saves go one at a time, in the order pressed; the server's answer is
  // taken only when nothing later is still on its way.
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const pending = useRef(0);
  const send = useCallback((request: () => Promise<HousePlanData>) => {
    pending.current += 1;
    chain.current = chain.current.then(request).then((saved) => {
      pending.current -= 1;
      if (!pending.current) queryClient.setQueryData(KEY, saved);
    }).catch((err: Error) => {
      pending.current -= 1;
      toast(`Couldn't save that: ${err.message}`, 'error');
      refetch();
    });
  }, [queryClient, refetch, toast]);

  const save = useCallback((changes: Record<string, Spot>) => {
    queryClient.setQueryData<HousePlanData>(KEY, (old) => old && {
      ...old,
      can_undo: true,
      changes: {
        ...old.changes,
        ...Object.fromEntries(Object.entries(changes).map(([id, spot]) => [id, { ...spot, waiting: true }])),
      },
    });
    send(() => putHousePlanChanges(changes));
  }, [queryClient, send]);

  const change = (light: PlanLight, patch: Partial<Spot>) => save({ [light.id]: { ...light.spot, ...patch } });
  const nudge = (light: PlanLight, dx: number, dy: number) => {
    if (light.spot.on_plan) save({ [light.id]: shift(light.spot, dx, dy) });
  };

  /* ── picking and placing ── */

  const stopPlacing = () => { setQueue(null); setCorners(null); setMoving(false); };

  /** Show the view a light can be seen or placed in. */
  const showRoomOf = (light: PlanLight) => {
    const spot = light.spot.position ?? light.spot.run?.[0];
    const own = views.find((v) => v.id !== 'all' && (spot
      ? v.level === light.spot.level && map!.rooms.some((r) => r.id === v.id && insidePolygon(spot, r.outline))
      : v.name === light.room));
    if (own) setViewId(own.id);
    else setViewId('all');
  };

  const startQueue = (ids: string[]) => {
    stopPlacing();
    setSelected(null);
    setSolo(null);
    setSweep(null);
    setQueue({ ids, at: 0 });
    const first = byId.get(ids[0]);
    if (first) {
      showRoomOf(first);
      if (first.line) setCorners([]);
    }
  };

  const advance = () => {
    if (!queue) return;
    const at = queue.at + 1;
    const next = byId.get(queue.ids[at] ?? '');
    setCorners(next?.line ? [] : null);
    setQueue(next ? { ids: queue.ids, at } : null);
    if (next) showRoomOf(next);
    else setViewId('all');
  };

  const placeAt = (light: PlanLight, where: Partial<Spot>) => {
    change(light, { on_plan: true, position: null, run: null, level: view!.level, ...where });
  };

  const finishLine = () => {
    if (!placing || !corners || corners.length < 2) return;
    placeAt(placing, { run: corners });
    setSelected(placing.id);
    advance();
  };

  const pointAt = (clientX: number, clientY: number): Point | null => {
    const rect = boxRef.current?.getBoundingClientRect();
    if (!rect || !plan) return null;
    const { box } = plan;
    return round([
      box.x + ((clientX - rect.left) / rect.width) * box.w,
      box.y + box.h - ((clientY - rect.top) / rect.height) * box.h,
    ]);
  };

  const tap = (e: React.MouseEvent) => {
    const point = pointAt(e.clientX, e.clientY);
    if (!point) return;
    if (placing) {
      if (corners) {
        if (corners.length < 64) setCorners([...corners, point]);
        return;
      }
      placeAt(placing, { position: point });
      setSelected(placing.id);
      advance();
    } else if (moving && current) {
      change(current, { on_plan: true, position: point, run: null, level: view!.level });
      setMoving(false);
    }
  };

  const drag = useRef<{ light: PlanLight; x: number; y: number; latest: Spot | null } | null>(null);
  const suppressClick = useRef(false);
  const startDrag = (e: React.PointerEvent<HTMLButtonElement>, f: StageFixture) => {
    suppressClick.current = false;
    const light = byId.get(f.key);
    if (!arrange || !light || queue || moving) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    drag.current = { light, x: e.clientX, y: e.clientY, latest: null };
  };
  const moveDrag = (e: React.PointerEvent) => {
    const d = drag.current;
    const rect = boxRef.current?.getBoundingClientRect();
    if (!d || !rect || !plan) return;
    if (!d.latest && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 4) return;
    const scale = plan.box.w / rect.width;
    d.latest = shift(d.light.spot, (e.clientX - d.x) * scale, (d.y - e.clientY) * scale);
    suppressClick.current = true;
    setSelected(d.light.id);
    setDragged({ id: d.light.id, spot: d.latest });
  };
  const endDrag = () => {
    const d = drag.current;
    drag.current = null;
    if (d?.latest) save({ [d.light.id]: d.latest });
    setDragged(null);
  };

  /* ── drawing ── */

  if (error) return <div className="empty-note">Could not read the house plan: {(error as Error).message}</div>;
  if (!data || !all) return <div className="empty-note">Loading…</div>;
  if (!map || !view) {
    return (
      <div className="empty-note">
        {data.map_error
          ? `Plan not readable. ${data.map_error}`
          : 'No house map yet. The rooms, furniture and lights appear here once its export is installed.'}
        {' '}<HelpLink topic="live-house-plan" />
      </div>
    );
  }

  const { box } = view;
  const x = (px: number) => px - box.x;
  const y = (py: number) => box.y + box.h - py;
  const points = (outline: Point[]) => outline.map(([px, py]) => `${x(px)},${y(py)}`).join(' ');
  const rooms = map.rooms.filter((r) => r.level === view.level);
  const furniture = (map.furniture ?? []).filter((f) => f.level === view.level);
  const hits = plan ? [...plan.fixtures].sort((a, b) => b.w * b.h - a.w * a.h) : [];
  const lit = lights.filter((l) => l.spot.on_plan && !l.suggestion && l.spot.level === view.level);
  const delay = (px: number, height: HeightBand) => (sweep?.kind === 'up'
    ? HEIGHTS.findIndex(([h]) => h === height) / HEIGHTS.length
    : Math.max(0, Math.min(1, (px - box.x) / box.w))) * SWEEP_MS;
  // Names are sized in inches, so they grow with a close-up and shrink on a
  // phone with the plan; 0.022 of the stage's width reads at both.
  const labels = roomLabels(rooms, box, box.w * 0.022,
    lit.flatMap((l) => (l.spot.run
      ? Array.from({ length: 24 }, (_, i) => alongRun(l.spot.run!, i / 23))
      : [l.spot.position!])),
    // a suggestion's dashed outline is its click target's edge
    hits.filter((f) => byId.get(f.key)!.suggestion)
      .map((f) => ({ x: box.x + f.x, y: box.y + box.h - f.y - f.h, w: f.w, h: f.h })));
  const openRun = corners ?? [];
  const turnable = current && !current.spot.run && current.spot.on_plan
    && (current.feed?.fixture.kind === 'matrix' || current.feed?.fixture.kind === 'frame');
  const ordered = (ids: PlanLight[]) => [...ids].sort((a, b) => (a.room ?? '~').localeCompare(b.room ?? '~'));
  const rows = new Map<string, PlanLight[]>();
  for (const light of ordered(unplaced)) {
    const name = light.room ?? 'Room unknown';
    rows.set(name, [...(rows.get(name) ?? []), light]);
  }

  return (
    <>
      <div className="live-room-bar">
        <div className="live-plan-views" role="group" aria-label="Part of the house">
          {views.map((v) => {
            const count = v.id === 'all' ? 0 : unplaced.filter((l) => l.room === v.name).length;
            return (
              <button key={v.id} type="button" className={v.id === view.id ? 'active' : ''}
                      aria-pressed={v.id === view.id}
                      onClick={() => { setViewId(v.id); setSweep(null); }}>
                {v.name}{count ? ` (${count} to place)` : ''}
              </button>
            );
          })}
        </div>
        <HelpLink topic="live-house-plan" />
        <span className="live-room-counts">
          {placed} placed · {unplaced.length + suggested.length} not placed
          {suggested.length ? `, ${suggested.length} of them suggested` : ''}
          {waiting ? ` · ${waiting} waiting for the house map` : ''}
        </span>
      </div>

      {placing && queue && (
        <div className="live-placing live-plan-placing">
          <span>
            {corners
              ? (corners.length
                ? <>Tap each corner of <strong>{placing.name}</strong>, then Finish.</>
                : <>Tap where <strong>{placing.name}</strong> starts.</>)
              : <>Tap the plan where <strong>{placing.name}</strong> is.</>}
            {queue.ids.length > 1 ? ` (${queue.at + 1} of ${queue.ids.length})` : ''}
          </span>
          {corners && corners.length > 1 && <button type="button" className="active" onClick={finishLine}>Finish</button>}
          {!!corners?.length && <button type="button" onClick={() => setCorners(corners.slice(0, -1))}>Undo corner</button>}
          {!corners?.length && placing.feed?.fixture.kind === 'strip' && (
            <button type="button" onClick={() => setCorners(corners ? null : [])}>
              {corners ? 'One spot instead' : 'Draw a line instead'}
            </button>
          )}
          {queue.at + 1 < queue.ids.length && <button type="button" onClick={advance}>Skip</button>}
          <button type="button" onClick={stopPlacing}>{corners?.length ? 'Cancel' : 'Done'}</button>
        </div>
      )}
      {moving && current && (
        <div className="live-placing live-plan-placing">
          <span>Tap the new spot for <strong>{current.name}</strong>.</span>
          <button type="button" onClick={() => setMoving(false)}>Cancel</button>
        </div>
      )}

      <div className="live-stage-wrap live-room live-plan">
        <div className="live-stage" ref={boxRef} style={{ '--live-ar': box.w / box.h } as React.CSSProperties}>
          <canvas ref={canvasRef} className="live-canvas" />
          <svg className="live-plan-house" viewBox={`0 0 ${box.w} ${box.h}`} aria-hidden="true">
            {furniture.map((f) => <polygon key={f.id} className="furniture" points={points(f.outline)} />)}
            {rooms.filter((r) => r.kind === 'area').map((r) => <polygon key={r.id} className="area" points={points(r.outline)} />)}
            {walls.map(([a, b], i) => <line key={i} className="wall" x1={x(a[0])} y1={y(a[1])} x2={x(b[0])} y2={y(b[1])} />)}
            {labels.map((l) => (
              <text key={l.id} x={x(l.x)} y={y(l.y)} style={{ fontSize: box.w * 0.022 }}>{l.text}</text>
            ))}
            {lit.filter((l) => l.upright && l.spot.position).map((l) => {
              const spot = l.spot.position!;
              const at = noteAt(UPRIGHT, spot, rooms, box, box.w * 0.018, lights.flatMap(
                (other) => (other.id !== l.id && other.spot.level === view.level && other.spot.position
                  ? [other.spot.position] : [])));
              return (
                <g key={l.id} className="upright">
                  <circle cx={x(spot[0])} cy={y(spot[1])} r={12} />
                  {at && <text x={x(at[0])} y={y(at[1])} style={{ fontSize: box.w * 0.018 }}>{UPRIGHT}</text>}
                </g>
              );
            })}
            {openRun.length > 0 && (
              <>
                <polyline className="drawing" points={points(openRun)} />
                {openRun.map((p, i) => <circle key={i} className={i ? 'corner' : 'start'} cx={x(p[0])} cy={y(p[1])} r={box.w * 0.008} />)}
              </>
            )}
            {current?.spot.run && current.spot.level === view.level && (
              <circle className="start" cx={x(current.spot.run[0][0])} cy={y(current.spot.run[0][1])} r={box.w * 0.008} />
            )}
            {sweep && lit.map((l) => (l.spot.run
              ? Array.from({ length: 12 }, (_, i) => alongRun(l.spot.run!, i / 11))
              : [l.spot.position!]).map((p, i) => (
              <circle key={`${sweep.n}/${l.id}/${i}`} className="sweep" cx={x(p[0])} cy={y(p[1])} r={box.w * 0.016}
                      style={{ animationDelay: `${delay(p[0], l.spot.height_band)}ms` }} />
            )))}
          </svg>
          {hits.map((f) => {
            const light = byId.get(f.key)!;
            return (
              <button key={f.key} type="button"
                      className={[
                        'live-hit', selected === f.key ? 'selected' : '', solo && solo !== f.key ? 'dimmed' : '',
                        arrange ? 'arrange' : '', light.suggestion ? 'suggestion' : '', f.count ? '' : 'quiet',
                      ].filter(Boolean).join(' ')}
                      style={{
                        left: `${(f.x / box.w) * 100}%`, top: `${(f.y / box.h) * 100}%`,
                        width: `${(f.w / box.w) * 100}%`, height: `${(f.h / box.h) * 100}%`,
                      }}
                      onPointerDown={(e) => startDrag(e, f)} onPointerMove={moveDrag}
                      onPointerUp={endDrag} onPointerCancel={endDrag}
                      onKeyDown={(e) => {
                        const arrow = ARROWS.find(([, dx, dy]) => e.key === (dx < 0 ? 'ArrowLeft' : dx > 0 ? 'ArrowRight' : dy > 0 ? 'ArrowUp' : 'ArrowDown'));
                        if (!arrow) return;
                        e.preventDefault();
                        setSelected(f.key);
                        nudge(light, arrow[1], arrow[2]);
                      }}
                      onClick={() => {
                        if (suppressClick.current) { suppressClick.current = false; return; }
                        setMoving(false);
                        setSelected(selected === f.key ? null : f.key);
                      }}
                      aria-label={`${light.name}, ${f.detail}`}>
                <span className="live-label">
                  <span className="live-label-name">{light.name}</span>
                  <span className="live-label-detail">{f.detail}</span>
                </span>
              </button>
            );
          })}
          {(placing || moving) && <div className="live-place-catcher" onClick={tap} />}
          {notice && (
            <div className="live-notice">
              <span>{notice}</span>
              {paused && <button type="button" onClick={onResume}>▶ Resume</button>}
            </div>
          )}
        </div>
      </div>

      {current && !placing && (
        <div className="live-selected">
          <span>
            <strong>{current.name}</strong>
            <span className="live-selected-detail">
              {' '}· {current.detail} · {current.suggestion ? 'suggested by the house map' : current.by ?? 'no spot yet'}
              {current.upright ? ` · ${UPRIGHT}` : ''}
            </span>
          </span>
          {current.note && <span className="live-selected-detail">{current.note}</span>}
          {current.suggestion && (
            <button type="button" className="active" onClick={() => change(current, {})}>Looks right</button>
          )}
          {current.spot.run ? (
            <>
              <button type="button" onClick={() => change(current, { run: [...current.spot.run!].reverse() })}>Swap ends</button>
              <button type="button" onClick={() => startQueue([current.id])}>Draw again</button>
            </>
          ) : current.spot.on_plan && (
            <button type="button" onClick={() => setMoving(true)}>Move</button>
          )}
          {current.spot.on_plan && (
            <>
              <span className="live-plan-group">
                {ARROWS.map(([mark, dx, dy, way]) => (
                  <button key={way} type="button" aria-label={`Move ${STEP_IN} inches ${way}`}
                          onClick={() => nudge(current, dx, dy)}>{mark}</button>
                ))}
              </span>
              {turnable && (
                <span className="live-plan-group">
                  <button type="button" title="Turn left" onClick={() => change(current, { turn: (current.spot.turn + 345) % 360 })}>⟲ 15°</button>
                  <button type="button" title="Turn right" onClick={() => change(current, { turn: (current.spot.turn + 15) % 360 })}>⟳ 15°</button>
                </span>
              )}
              <span className="live-plan-group" role="group" aria-label="Height">
                {HEIGHTS.map(([band, label]) => (
                  <button key={band} type="button" className={current.spot.height_band === band ? 'active' : ''}
                          aria-pressed={current.spot.height_band === band}
                          onClick={() => change(current, { height_band: band })}>{label}</button>
                ))}
              </span>
              {current.feed && !current.suggestion && (
                <button type="button" className={solo === current.id ? 'active' : ''}
                        onClick={() => setSolo(solo === current.id ? null : current.id)}>
                  {solo === current.id ? 'Show all' : 'Solo'}
                </button>
              )}
              <button type="button" onClick={() => {
                change(current, { on_plan: false, position: null, run: null, turn: 0 });
                setSelected(null);
                setSolo(null);
              }}>Take off the plan</button>
            </>
          )}
          {current.feed && <button type="button" onClick={() => onSettings(current)}>Open settings</button>}
          <button type="button" aria-label="Close" onClick={() => { setSelected(null); setSolo(null); setMoving(false); }}>✕</button>
        </div>
      )}

      <div className="live-tray">
        <button type="button" className={arrange ? 'active' : ''} aria-pressed={arrange}
                onClick={() => { setArrange(!arrange); stopPlacing(); }}
                title="Drag a light on the plan to move it.">
          ✥ Arrange
        </button>
        <button type="button" disabled={!data.can_undo} onClick={() => { stopPlacing(); send(undoHousePlan); }}>Undo</button>
        <button type="button" disabled={!lit.length} onClick={() => setSweep({ kind: 'east', n: (sweep?.n ?? 0) + 1 })}>
          ▶ Show the order, west to east
        </button>
        <button type="button" disabled={!lit.length} onClick={() => setSweep({ kind: 'up', n: (sweep?.n ?? 0) + 1 })}>
          ▶ Low to high
        </button>
        <span className="live-list-detail">On this picture only, with the lights you placed.</span>
      </div>

      <div className="live-tray">
        {unplaced.length ? (
          <>
            <span className="live-tray-title">No spot yet ({unplaced.length})</span>
            <button type="button" onClick={() => startQueue(ordered(unplaced).map((l) => l.id))}>
              {unplaced.length === 1 ? 'Place it' : `Place all ${unplaced.length}, one after another`}
            </button>
          </>
        ) : !suggested.length && <span className="live-tray-title">Every light has a place.</span>}
      </div>
      {[...rows].map(([room, members]) => (
        <div className="live-tray" key={room}>
          <span className="live-list-detail">{room}</span>
          {members.map((l) => (
            <button key={l.id} type="button" className={placing?.id === l.id ? 'active' : ''}
                    onClick={() => startQueue([l.id])}>
              {l.name} <span className="live-list-detail">{l.detail}</span>
            </button>
          ))}
        </div>
      ))}
      {suggested.length > 0 && (
        <div className="live-tray">
          <span className="live-tray-title">Suggested spots ({suggested.length})</span>
          <button type="button" onClick={() => save(Object.fromEntries(suggested.map((l) => [l.id, l.spot])))}>
            {suggested.length === 1 ? 'It looks right' : `All ${suggested.length} look right`}
          </button>
          {suggested.map((l) => (
            <button key={l.id} type="button" className={selected === l.id ? 'active' : ''}
                    onClick={() => { setSelected(l.id); showRoomOf(l); }}>
              {l.name}
            </button>
          ))}
        </div>
      )}

      <div className="live-room-caption">
        Rooms and furniture come from the house map. A dashed outline is only a suggestion and counts once you accept it.
        Light in another room? Pick that room above, then tap. A spot is good to about 6 inches.
        {all.notes.map((note) => <span key={note}> {note}</span>)}
      </div>
    </>
  );
}
