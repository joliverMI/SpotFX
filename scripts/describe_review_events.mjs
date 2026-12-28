/** Words show-log items the way the Review page does: the real
 * describeEvent() in spectra/web/src/review/describeEvent.ts, transpiled
 * with esbuild (the check_drop_colour_review.mjs pattern: real source, no
 * DOM). Reads a JSON array of review timeline items (the shape
 * GET /api/review/timeline serves) from the file named on the command line
 * and prints a JSON array of the sentences, one per item, in order.
 *
 * Run: node scripts/describe_review_events.mjs <items.json>
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const TS = path.join(REPO, 'spectra/web/src/review/describeEvent.ts');

const itemsFile = process.argv[2];
if (!itemsFile) {
  console.error('usage: node scripts/describe_review_events.mjs <items.json>');
  process.exit(2);
}

const out = mkdtempSync(path.join(tmpdir(), 'describe-review-events-'));
try {
  const js = path.join(out, 'describeEvent.mjs');
  execFileSync('npx', ['esbuild', TS, '--format=esm', `--outfile=${js}`], {
    cwd: path.join(REPO, 'spectra/web'), stdio: ['ignore', 'ignore', 'inherit'],
  });
  const { describeEvent } = await import(js);
  const items = JSON.parse(readFileSync(itemsFile, 'utf8'));
  process.stdout.write(JSON.stringify(items.map((item) => describeEvent(item))));
} finally {
  rmSync(out, { recursive: true, force: true });
}
