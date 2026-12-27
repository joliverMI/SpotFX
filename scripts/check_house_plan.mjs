/** The Live view's House plan position table (spectra/web/src/live/housePlan.ts),
 * driven as the real module (transpiled with esbuild).
 *
 * Intent: Javi asked to see the LED placements on his house map and add lights
 * to it; the approved plan says a suggestion is an unlit outline
 * until accepted, an unplaced light stays in the list, a new device appears
 * there by itself, each marker says who placed it, and no wall is drawn where
 * the map has an open passage. The house here is invented.
 *
 * Run: node scripts/check_house_plan.mjs
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const out = mkdtempSync(path.join(tmpdir(), 'house-plan-'));
const js = path.join(out, 'housePlan.mjs');
execFileSync('npx', ['esbuild', path.join(REPO, 'spectra/web/src/live/housePlan.ts'),
  '--bundle', '--format=esm', `--outfile=${js}`], {
  cwd: path.join(REPO, 'spectra/web'), stdio: ['ignore', 'ignore', 'inherit'],
});
const {
  housePlanPositions, planLights, planViews, roomLabels, wallSegments,
} = await import(pathToFileURL(js).href);

let failures = 0;
const ok = (cond, msg) => {
  if (cond) console.log(`  ✓ ${msg}`);
  else { console.log(`  ✗ ${msg}`); failures += 1; }
};

const fixture = (id, kind, count, src = null) => (
  { device_id: id, name: id, type: 'wled', kind, orient: 'h', count, src, grid: null, held: null });
const virtual = (id, cells, fixtures) => (
  { id, name: id, rows: 1, cols: cells, cells, mapping: 'copy', hex_lattice: false, held: null, fixtures });
const layout = {
  source: 'stored',
  virtuals: [
    virtual('strips', 8, [fixture('shelf', 'strip', 8), fixture('new-strip', 'strip', 4)]),
    virtual('hues', 1, [fixture('hues', 'bulbs', 3, [0, 0, 0])]),
  ],
};
const light = (spectra_id, position, more = {}) => ({
  spectra_id, name: spectra_id, level: 'main', room: 'den', placed: !!position, position, run: null,
  height_band: position ? 'high' : null, sure: position ? 'approximate' : null,
  source: position ? 'owner' : null, name_note: null, ...more,
});
const room = (id, outline) => ({ id, name: id, level: 'main', sure: 'approximate', kind: 'room', outline });
// no `openings` and no `upright`: an export from before the map had them
const map = {
  map_version: 'v1',
  rooms: [room('den', [[0, 0], [100, 0], [100, 80], [0, 80]]),
    room('nook', [[100, 0], [160, 0], [160, 80], [100, 80]])],
  furniture: [],
  lights: [
    light('hues/One', [20, 20]),
    light('hues/Two', [40, 40], { sure: 'guess', source: 'crew' }),
    light('hues/Three', null),
    light('shelf', null, { run: [[10, 70], [80, 70]], placed: true, height_band: 'low', sure: 'approximate', source: 'owner' }),
  ],
};
const data = (changes = {}) => ({ map, map_error: null, changes, can_undo: false });
const table = (d) => {
  const { lights } = planLights(layout, d);
  const view = planViews(map, lights)[0];
  return { lights, view, plan: housePlanPositions(layout, map, lights, view) };
};
const by = (list, key) => list.find((item) => item.key === key || item.id === key);

console.log('ONE — placed, suggested, unplaced');
{
  const { lights, plan, view } = table(data());
  ok(by(plan.fixtures, 'hues/One').count === 1, 'a placed bulb has one lit point');
  const [x, y] = [plan.xy[by(plan.fixtures, 'hues/One').first * 2], plan.xy[by(plan.fixtures, 'hues/One').first * 2 + 1]];
  ok(Math.abs(x + view.box.x - 20) < 1e-4 && Math.abs(view.box.y + view.box.h - y - 20) < 1e-4,
    'at its house spot, north up');
  ok(by(plan.fixtures, 'hues/Two').count === 0 && by(lights, 'hues/Two').suggestion,
    'a guess is a click target with no lit point');
  ok(!by(plan.fixtures, 'hues/Three') && by(lights, 'hues/Three').spot.on_plan === false,
    'an unplaced light is listed and not drawn');
  ok(!by(plan.fixtures, 'new-strip') && by(lights, 'new-strip')?.spot.on_plan === false,
    'a device the map has never heard of is listed by itself');
  ok(by(plan.fixtures, 'shelf').count === 8, 'a strip lights every pixel along its line');
  ok(plan.pointCount === 9, 'nothing else has a point');
  ok(by(lights, 'hues/One').by === 'placed by you', 'his spot says he placed it');
  ok(by(lights, 'hues/Two').by === 'suggested by the house map', 'a guess says the map suggests it');
}

console.log('TWO — a change made on the view');
{
  const spot = { on_plan: true, position: [40, 40], run: null, height_band: 'high', level: 'main', turn: 0 };
  const { lights, plan } = table(data({ 'hues/Two': { ...spot, waiting: true }, 'new-strip': { ...spot, waiting: true } }));
  ok(by(plan.fixtures, 'hues/Two').count === 1 && !by(lights, 'hues/Two').suggestion,
    'an accepted suggestion lights');
  ok(by(lights, 'hues/Two').by === 'placed by you, waiting for the house map', 'and says it is waiting');
  ok(by(plan.fixtures, 'new-strip').count === 4, 'a new strip lights once placed');
  const off = table(data({ 'hues/One': { ...spot, on_plan: false, position: null, waiting: true } }));
  ok(!by(off.plan.fixtures, 'hues/One'), 'a light taken off the plan is not drawn');
  const crews = { ...map, lights: [light('hues/One', [20, 20], { source: 'crew' })] };
  const back = { ...spot, position: [20, 20], waiting: false };
  ok(planLights(layout, { ...data({ 'hues/One': back }), map: crews }).lights[0].by === 'placed by crew',
    'a light put back where the map has it says who placed it on the map');
}

console.log('THREE — walls');
{
  const onShared = (walls) => walls.filter(([a, b]) => a[0] === 100 && b[0] === 100);
  ok(onShared(wallSegments(map.rooms, [])).length === 2, 'two rooms, a wall from each on the shared edge');
  const all = onShared(wallSegments(map.rooms, [{ id: 'o', level: 'main', line: [[100, 0], [100, 80]] }]));
  ok(all.length === 0, 'none where the whole edge is open');
  const part = onShared(wallSegments(map.rooms, [{ id: 'o', level: 'main', line: [[100, 20], [100, 50]] }]));
  ok(part.length === 4 && part.every(([a, b]) => Math.max(a[1], b[1]) <= 20 || Math.min(a[1], b[1]) >= 50),
    'and a doorway leaves the wall either side of it');
}

console.log('FOUR — room names');
{
  const den = [map.rooms[0]];
  const box = { x: 0, y: 0, w: 100, h: 80 };
  const [free] = roomLabels(den, box, 5, []);
  const outline = { x: 20, y: free.y - 8, w: 60, h: 16 };
  const [moved] = roomLabels(den, box, 5, [], [outline]);
  const half = (moved.text.length * 5) / 4;
  ok(moved.x + half <= outline.x || moved.x - half >= outline.x + outline.w
    || Math.abs(moved.y - (outline.y + outline.h / 2)) >= outline.h / 2 + 2.5,
  'a name moves off a suggestion\'s dashed outline');
  ok(roomLabels(den, box, 5, [], [box]).length === 1, 'and stays when the outline covers the whole room');
}

if (failures) {
  console.log(`\n${failures} FAILED`);
  process.exit(1);
}
console.log('\nall passed');
