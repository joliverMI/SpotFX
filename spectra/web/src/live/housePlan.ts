/** The Live view's HOUSE PLAN: the third position table for the same renderer.
 *
 * THE STAGE IS THE HOUSE MAP, seen from above, in inches: x east, y north,
 * drawn with north up. It says where a light HANGS. It is not a source under
 * the room map (roomMap.ts), which says where light lands in a camera's
 * picture, and nothing outside this view reads it.
 *
 * NO LIGHT IS DRAWN WHERE NOBODY PUT IT. A light nobody has placed has no
 * point and no click target (it is listed instead); a suggestion — a spot
 * the map only guesses at — has a click target drawn as an outline and no
 * lit point.
 *
 * The map comes from the server (spectra/services/house_plan.py, the binding
 * statement of the stored shapes). Sizes are drawing conventions: the map
 * holds one spot, or a line, per light and nothing about its size. */
import { boxFor, detailFor } from './positions';
import type { LiveFixture, LiveLayout, LiveVirtual, StageFixture, StagePlan } from './positions';

export type Point = [number, number];
export type HeightBand = 'low' | 'middle' | 'high';

export interface MapShape { id: string; name: string; level: string; outline: Point[]; sure: string; kind?: string }
export interface MapOpening { id: string; level: string; line: Point[] }
export interface MapLight {
  spectra_id: string | null;
  /** Id of the room it is in. */
  room?: string | null;
  name: string;
  level: string;
  placed: boolean;
  position: Point | null;
  run: Point[] | null;
  height_band: HeightBand | null;
  upright?: boolean;
  sure: string | null;
  source: string | null;
  name_note: string | null;
}
export interface HouseMap {
  map_version: string;
  rooms: MapShape[];
  openings?: MapOpening[];
  furniture?: MapShape[];
  lights: MapLight[];
}

/** One light's wanted place, as the server stores it. */
export interface Spot {
  on_plan: boolean;
  position: Point | null;
  run: Point[] | null;
  height_band: HeightBand;
  level: string;
  turn: number;
}
export interface HousePlanData {
  map: HouseMap | null;
  /** Why the map file cannot be read; null when it can or none is there. */
  map_error: string | null;
  changes: Record<string, Spot & { waiting: boolean }>;
  can_undo: boolean;
}

export interface PlanLight {
  id: string;
  deviceId: string;
  name: string;
  /** What it is: "88 LEDs", "bulb". */
  detail: string;
  spot: Spot;
  suggestion: boolean;
  /** Changed here and not on the house map yet. */
  waiting: boolean;
  /** Who put it where it is; null while it has no place. */
  by: string | null;
  upright: boolean;
  /** Placed as a line rather than one spot. */
  line: boolean;
  /** The room the map says it is in, by name. */
  room: string | null;
  note: string | null;
  /** Where its colour comes from; null when Spectra is not driving it. */
  feed: { virtual: LiveVirtual; fixture: LiveFixture } | null;
}

export interface PlanLights {
  lights: PlanLight[];
  /** Things the list cannot show as a light of its own. */
  notes: string[];
}

const OFF_PLAN: Spot = {
  on_plan: false, position: null, run: null, height_band: 'middle', level: 'main', turn: 0,
};

const spotOf = (change: Spot): Spot => ({
  on_plan: change.on_plan, position: change.position, run: change.run,
  height_band: change.height_band, level: change.level, turn: change.turn,
});

function detailOf(fixture: LiveFixture | undefined, virtual: LiveVirtual | undefined, bulb: boolean): string {
  if (bulb) return 'bulb';
  return fixture && virtual ? detailFor(fixture, virtual) : 'not driven by Disco Lights now';
}

/** Every light the map or Spectra knows, with `changes` laid over the map. A
 * device Spectra drives that the map has never heard of is included, unplaced,
 * so a new one shows up in the list by itself. */
export function planLights(layout: LiveLayout, data: HousePlanData): PlanLights {
  const feeds = new Map<string, { virtual: LiveVirtual; fixture: LiveFixture }>();
  for (const virtual of layout.virtuals) {
    for (const fixture of virtual.fixtures) {
      if (!feeds.has(fixture.device_id)) feeds.set(fixture.device_id, { virtual, fixture });
    }
  }
  const lights: PlanLight[] = [];
  const mapped = new Map<string, number>();
  for (const m of data.map?.lights ?? []) {
    if (!m.spectra_id) continue;
    const slash = m.spectra_id.indexOf('/');
    const deviceId = slash < 0 ? m.spectra_id : m.spectra_id.slice(0, slash);
    mapped.set(deviceId, (mapped.get(deviceId) ?? 0) + 1);
    const feed = feeds.get(deviceId) ?? null;
    const change = data.changes[m.spectra_id];
    const spot: Spot = change ? spotOf(change) : m.placed
      ? {
        on_plan: true, position: m.run ? null : m.position, run: m.run,
        height_band: m.height_band ?? 'middle', level: m.level, turn: 0,
      }
      : { ...OFF_PLAN, level: m.level };
    const suggestion = !change && m.placed && m.sure === 'guess';
    let by: string | null = null;
    if (spot.on_plan) {
      // A light put back where the map has it keeps its change until the next
      // export, but the map still says who placed it. A turn is never on the
      // map, so a turned light is his.
      if (change?.waiting) by = 'placed by you, waiting for the house map';
      else if (change?.turn) by = 'placed by you';
      else if (suggestion) by = 'suggested by the house map';
      else by = m.source === 'owner' ? 'placed by you' : `placed by ${m.source ?? 'the house map'}`;
    }
    lights.push({
      id: m.spectra_id, deviceId, name: m.name,
      detail: detailOf(feed?.fixture, feed?.virtual, slash >= 0),
      spot, suggestion, waiting: !!change?.waiting, by,
      upright: !!m.upright, line: !!(spot.run ?? m.run), note: m.name_note, feed,
      room: data.map?.rooms.find((r) => r.id === m.room)?.name ?? null,
    });
  }
  const notes: string[] = [];
  for (const [deviceId, feed] of feeds) {
    const { fixture, virtual } = feed;
    const count = mapped.get(deviceId) ?? 0;
    if (count) {
      const extra = fixture.kind === 'bulbs' ? fixture.count - count : 0;
      if (extra > 0) notes.push(`${extra} of the bulbs in ${fixture.name} are not on the house map.`);
      continue;
    }
    const change = data.changes[deviceId];
    const spot = change ? spotOf(change) : OFF_PLAN;
    lights.push({
      id: deviceId, deviceId, name: fixture.name, detail: detailFor(fixture, virtual), spot,
      suggestion: false, waiting: !!change?.waiting,
      by: spot.on_plan ? 'placed by you, waiting for the house map' : null,
      upright: false, line: !!spot.run, room: null, note: null, feed,
    });
  }
  return { lights, notes };
}

/* ── the views ── */

export interface PlanBox { x: number; y: number; w: number; h: number }
export interface PlanView { id: string; name: string; level: string; box: PlanBox }

const spotPoints = (spot: Spot): Point[] => (!spot.on_plan ? []
  : spot.run ?? (spot.position ? [spot.position] : []));

function bounds(points: Point[]): PlanBox {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
}

export function insidePolygon([x, y]: Point, polygon: Point[]): boolean {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [xi, yi] = polygon[i];
    const [xj, yj] = polygon[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** `box` grown to `ratio` (width over height) about its centre, with a margin. */
function framed(box: PlanBox, ratio: number, margin: number): PlanBox {
  const w = Math.max(box.w + margin * 2, (box.h + margin * 2) * ratio);
  const h = w / ratio;
  return { x: box.x + box.w / 2 - w / 2, y: box.y + box.h / 2 - h / 2, w, h };
}

/** "Whole house", then a close-up of each room that holds a light and of each
 * other level. All share the whole house's shape, so the stage never jumps. */
export function planViews(map: HouseMap, lights: PlanLight[]): PlanView[] {
  const main = map.rooms.filter((r) => r.level === 'main').flatMap((r) => r.outline);
  const ground = lights.filter((l) => l.spot.level === 'main').flatMap((l) => spotPoints(l.spot));
  const all = bounds(main.length || ground.length ? [...main, ...ground] : [[0, 0], [160, 90]]);
  const ratio = Math.max(1, (all.w + 24) / (all.h + 24));
  const views: PlanView[] = [{ id: 'all', name: 'Whole house', level: 'main', box: framed(all, ratio, 12) }];
  for (const room of map.rooms) {
    const held = lights.filter((l) => l.spot.level === room.level
      && spotPoints(l.spot).some((p) => insidePolygon(p, room.outline)));
    const wanted = lights.some((l) => !l.spot.on_plan && l.room === room.name);
    if (!held.length && !wanted && room.level === 'main') continue;
    views.push({
      id: room.id, name: room.name, level: room.level,
      box: framed(bounds(room.outline), ratio, 24),
    });
  }
  return views;
}

/* ── walls ── */

export type Segment = [Point, Point];

/** Every room's edges with the open passages cut out of them: where the map
 * says there is no wall, none is drawn. Areas (a porch) have no walls and are
 * not included. */
export function wallSegments(rooms: MapShape[], openings: MapOpening[]): Segment[] {
  const TOL = 1.5;
  const walls: Segment[] = [];
  for (const room of rooms) {
    if (room.kind === 'area') continue;
    room.outline.forEach((a, i) => {
      const b = room.outline[(i + 1) % room.outline.length];
      const length = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (!length) return;
      const ux = (b[0] - a[0]) / length;
      const uy = (b[1] - a[1]) / length;
      const along = (p: Point) => (p[0] - a[0]) * ux + (p[1] - a[1]) * uy;
      const off = (p: Point) => Math.abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux);
      let kept: Point[] = [[0, length]];
      for (const opening of openings) {
        const [p, q] = opening.line;
        if (opening.level !== room.level || off(p) > TOL || off(q) > TOL) continue;
        const from = Math.min(along(p), along(q));
        const to = Math.max(along(p), along(q));
        kept = kept.flatMap(([s, e]): Point[] => [[s, Math.min(e, from)], [Math.max(s, to), e]])
          .filter(([s, e]) => e - s > TOL);
      }
      for (const [s, e] of kept) {
        walls.push([[a[0] + ux * s, a[1] + uy * s], [a[0] + ux * e, a[1] + uy * e]]);
      }
    });
  }
  return walls;
}

/* ── names on the plan ── */

/** A character's width as a share of the type size, in the plan's bold face. */
const CHAR_W = 0.56;

export interface PlanLabel { id: string; text: string; x: number; y: number }

/** Where each room's name goes on a view `box`: inside its own outline, as
 * near the top middle as it fits without covering another name or one of
 * `avoid`. It keeps off `outlines` too, unless that leaves the room no place at
 * all. A room too small to hold its name goes unnamed; bigger rooms
 * choose first. House inches, `y` the text's middle. */
export function roomLabels(
  rooms: MapShape[], box: PlanBox, fontSize: number, avoid: Point[], outlines: PlanBox[] = [],
): PlanLabel[] {
  const taken: PlanBox[] = avoid.map(([x, y]) => ({ x: x - 6, y: y - 6, w: 12, h: 12 }));
  const hits = (a: PlanBox, others: PlanBox[]) => [...taken, ...others].some(
    (b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h);
  const area = (r: MapShape) => { const b = bounds(r.outline); return b.w * b.h; };
  const labels: PlanLabel[] = [];
  for (const room of [...rooms].sort((a, b) => area(b) - area(a))) {
    const b = bounds(room.outline);
    const w = room.name.length * fontSize * CHAR_W;
    const h = fontSize * 1.3;
    const want: Point = [b.x + b.w / 2, b.y + b.h - h];
    const spots: Point[] = [];
    for (let i = 0; i <= 12; i++) {
      for (let j = 0; j <= 12; j++) spots.push([b.x + (b.w * i) / 12, b.y + (b.h * j) / 12]);
    }
    spots.push(want);
    spots.sort((p, q) => Math.hypot(p[0] - want[0], p[1] - want[1]) - Math.hypot(q[0] - want[0], q[1] - want[1]));
    const fits = (others: PlanBox[]) => spots.find(([x, y]) => {
      const at = { x: x - w / 2, y: y - h / 2, w, h };
      const gx = fontSize * 0.15;
      const gy = fontSize * 0.35;
      const corners: Point[] = [
        [at.x - gx, at.y - gy], [at.x + w + gx, at.y - gy],
        [at.x - gx, at.y + h + gy], [at.x + w + gx, at.y + h + gy]];
      const onStage = at.x >= box.x && at.x + w <= box.x + box.w && at.y >= box.y && at.y + h <= box.y + box.h;
      return onStage && corners.every((c) => insidePolygon(c, room.outline)) && !hits(at, others);
    });
    const spot = fits(outlines) ?? fits([]);
    if (!spot) continue;
    const [x, y] = spot;
    taken.push({ x: x - w / 2, y: y - h / 2, w, h });
    labels.push({ id: room.id, text: room.name, x, y });
  }
  return labels;
}

/** Where the words about one spot go: just under it, or just over it when
 * something in `avoid` is under it; centred as near the spot as its room's
 * walls allow. Null when the view cannot show them whole. */
export function noteAt(
  text: string, spot: Point, rooms: MapShape[], box: PlanBox, fontSize: number, avoid: Point[],
): Point | null {
  const half = (text.length * fontSize * CHAR_W) / 2;
  const room = rooms.find((r) => insidePolygon(spot, r.outline));
  let x = spot[0];
  if (room) {
    const b = bounds(room.outline);
    const gap = fontSize * 0.4;
    x = Math.max(b.x + half + gap, Math.min(b.x + b.w - half - gap, x));
  }
  const reach = 12 + fontSize;
  const places: Point[] = [[x, spot[1] - reach], [x, spot[1] + reach]];
  const shown = places.filter(([px, py]) => px - half >= box.x && px + half <= box.x + box.w
    && py - fontSize >= box.y && py + fontSize <= box.y + box.h);
  const clear = shown.find(([px, py]) => !avoid.some(
    ([ax, ay]) => Math.abs(ax - px) < half + 6 && Math.abs(ay - py) < fontSize / 2 + 6));
  return clear ?? shown[0] ?? null;
}

/* ── the position table ── */

export interface PlanStage extends StagePlan {
  /** The part of the house on the stage, inches. */
  box: PlanBox;
}

const CRYSTAL_W = 36;
const TV_W = 72;
const LED = 3.4;
const BULB = 9;
const CLUSTER_R = 9;
const MIN_HIT = 14;
const GOLDEN = Math.PI * (3 - Math.sqrt(5));

/** The point a fraction `f` of the way along a line. */
export function alongRun(run: Point[], f: number): Point {
  const lengths = run.slice(1).map((p, i) => Math.hypot(p[0] - run[i][0], p[1] - run[i][1]));
  let left = f * lengths.reduce((n, l) => n + l, 0);
  for (let i = 0; i < lengths.length; i++) {
    if (left <= lengths[i] || i === lengths.length - 1) {
      const t = lengths[i] ? Math.min(1, left / lengths[i]) : 0;
      return [run[i][0] + (run[i + 1][0] - run[i][0]) * t, run[i][1] + (run[i + 1][1] - run[i][1]) * t];
    }
    left -= lengths[i];
  }
  return run[0];
}

interface Dot { x: number; y: number; size: number; src: number }

/** One placed light's points, house coordinates. */
function lightDots(light: PlanLight, furniture: MapShape[]): Dot[] {
  const { spot } = light;
  const fixture = light.feed?.fixture;
  const bulb = light.detail === 'bulb';
  const count = bulb || !fixture ? 1 : fixture.count;
  const src = (i: number) => (fixture?.src ? fixture.src[i] : bulb ? 0 : i);
  if (spot.run) {
    const points = count > 1 ? count : 60;
    return Array.from({ length: points }, (_, i) => {
      const [x, y] = alongRun(spot.run!, i / (points - 1));
      return { x, y, size: LED, src: src(count > 1 ? i : 0) };
    });
  }
  const [cx, cy] = spot.position!;
  if (count === 1) {
    // A single pixel lying low under a table is a glow round the table's edge.
    const table = !bulb && spot.height_band === 'low' ? furniture.find(
      (f) => /table/i.test(f.name) && f.level === spot.level && insidePolygon([cx, cy], f.outline)) : undefined;
    if (table) {
      const loop = [...table.outline, table.outline[0]];
      return Array.from({ length: 48 }, (_, i) => {
        const [x, y] = alongRun(loop, i / 48);
        return { x, y, size: LED, src: src(0) };
      });
    }
    return [{ x: cx, y: cy, size: BULB, src: src(0) }];
  }
  const cos = Math.cos((spot.turn * Math.PI) / 180);
  const sin = Math.sin((spot.turn * Math.PI) / 180);
  // `x` east and `y` north of the light's own spot, turned clockwise
  const at = (x: number, y: number, size: number, i: number): Dot => (
    { x: cx + x * cos + y * sin, y: cy - x * sin + y * cos, size, src: src(i) });
  const { virtual } = light.feed!;
  if (fixture!.kind === 'matrix' || fixture!.kind === 'frame') {
    const xy = new Float32Array(count * 2);
    const size = new Float32Array(count);
    const shape = boxFor(virtual, fixture!);
    shape.place(0, 0, xy, size, 0);
    const scale = (fixture!.kind === 'matrix' ? CRYSTAL_W : TV_W) / shape.w;
    // A screen's backlight seen from above is a line the screen's width.
    return Array.from({ length: count }, (_, i) => at(
      (xy[i * 2] - shape.w / 2) * scale,
      fixture!.kind === 'matrix' ? (shape.h / 2 - xy[i * 2 + 1]) * scale : 0,
      fixture!.kind === 'matrix' ? size[i] * scale : LED, i));
  }
  return Array.from({ length: count }, (_, i) => {
    const r = CLUSTER_R * Math.sqrt((i + 0.5) / count);
    return at(r * Math.cos(i * GOLDEN), r * Math.sin(i * GOLDEN), LED, i);
  });
}

/** The stage plan for one view. Every light on the view's level with a place
 * gets a click target; only a placed (not merely suggested) one that Spectra
 * drives gets points. */
export function housePlanPositions(
  layout: LiveLayout, map: HouseMap, lights: PlanLight[], view: PlanView,
): PlanStage {
  const { box } = view;
  const top = box.y + box.h;
  const shown = lights.filter((l) => l.spot.on_plan && l.spot.level === view.level);
  const drawn = shown.map((light) => ({ light, dots: lightDots(light, map.furniture ?? []) }));
  const lit = drawn.filter((d) => d.light.feed && !d.light.suggestion);
  const pointCount = lit.reduce((n, d) => n + d.dots.length, 0);
  const plan: PlanStage = {
    width: box.w, height: box.h, box, pointCount,
    xy: new Float32Array(pointCount * 2), size: new Float32Array(pointCount),
    src: new Uint32Array(pointCount), groups: [], fixtures: [],
  };
  const target = (light: PlanLight, dots: Dot[], first: number, count: number): StageFixture => {
    const x0 = Math.min(...dots.map((d) => d.x - d.size / 2));
    const x1 = Math.max(...dots.map((d) => d.x + d.size / 2));
    const y0 = Math.min(...dots.map((d) => d.y - d.size / 2));
    const y1 = Math.max(...dots.map((d) => d.y + d.size / 2));
    const w = Math.max(x1 - x0, MIN_HIT);
    const h = Math.max(y1 - y0, MIN_HIT);
    return {
      key: light.id, deviceId: light.deviceId, visId: light.feed?.virtual.id ?? '',
      name: light.name, detail: `${light.detail} · ${light.by}`,
      kind: light.feed?.fixture.kind ?? 'dot', first, count,
      x: (x0 + x1) / 2 - w / 2 - box.x, y: top - (y0 + y1) / 2 - h / 2, w, h,
    };
  };
  let next = 0;
  for (const virtual of layout.virtuals) {
    const groupFirst = next;
    for (const { light, dots } of lit) {
      if (light.feed!.virtual !== virtual) continue;
      plan.fixtures.push(target(light, dots, next, dots.length));
      for (const dot of dots) {
        plan.xy[next * 2] = dot.x - box.x;
        plan.xy[next * 2 + 1] = top - dot.y;
        plan.size[next] = dot.size;
        plan.src[next] = dot.src;
        next++;
      }
    }
    if (next > groupFirst) {
      plan.groups.push({ visId: virtual.id, first: groupFirst, count: next - groupFirst, cells: virtual.cells });
    }
  }
  for (const { light, dots } of drawn) {
    if (!light.feed || light.suggestion) plan.fixtures.push(target(light, dots, 0, 0));
  }
  return plan;
}
