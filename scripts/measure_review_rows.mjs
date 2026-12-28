/** Lays out the Review page's show-log rows at one screen width and reports
 * where each row's sentence ends: the real ReviewEntryList and
 * ReviewNoteDetail with the real tokens.css, bundled with esbuild and drawn
 * by a headless Chromium. Reads a JSON array of review timeline items (the
 * shape GET /api/review/timeline serves) and prints
 * {width, rows: [{where, text, lines, textRight, rowRight, textBottom, rowBottom}]}.
 *
 * The page sits in an iframe of the asked width because a Chromium window
 * may refuse to be as narrow as a phone; media queries follow the iframe.
 *
 * Run: node scripts/measure_review_rows.mjs <items.json> <chromium> <width>
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const WEB = path.join(REPO, 'spectra/web');
const { build } = createRequire(path.join(WEB, 'package.json'))('esbuild');

const [itemsFile, chromium, width] = process.argv.slice(2);
if (!width) {
  console.error('usage: node scripts/measure_review_rows.mjs <items.json> <chromium> <width>');
  process.exit(2);
}

const PAGE = `
import '../styles/tokens.css';
import { flushSync } from 'react-dom';
import { createRoot } from 'react-dom/client';
import ReviewEntryList from './components/ReviewEntryList';
import ReviewNoteDetail from './components/ReviewNoteDetail';

const timeline = ${JSON.stringify(JSON.parse(readFileSync(itemsFile, 'utf8')))};
flushSync(() => createRoot(document.getElementById('root')).render(
  <main>
    <div className="card">
      <ReviewEntryList timeline={timeline} selectedIndex={0} onSelect={() => {}} />
    </div>
    <div className="card">
      <ReviewNoteDetail timeline={timeline} selectedIndex={0} noteIndices={[]} onSelect={() => {}} />
    </div>
  </main>,
));

const measure = (where, selector) => [...document.querySelectorAll(selector)].map((row) => {
  const sentence = row.querySelector('.review-entry-event-text').lastChild;
  const range = document.createRange();
  range.selectNodeContents(sentence);
  const text = range.getBoundingClientRect();
  const box = row.getBoundingClientRect();
  return {
    where, text: sentence.data,
    lines: new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size,
    textRight: text.right, rowRight: box.right, textBottom: text.bottom, rowBottom: box.bottom,
  };
});
parent.report({
  width: window.innerWidth,
  rows: [...measure('list', '.review-entry-row'),
    ...measure('detail', '.review-note-detail-context-row')],
});
`;

const out = mkdtempSync(path.join(tmpdir(), 'measure-review-rows-'));
try {
  const { outputFiles } = await build({
    stdin: { contents: PAGE, resolveDir: path.join(WEB, 'src/review'), loader: 'tsx' },
    bundle: true, write: false, outdir: out, jsx: 'automatic', logLevel: 'error',
    define: { 'process.env.NODE_ENV': '"production"' },
  });
  const file = (ext) => outputFiles.find((f) => f.path.endsWith(ext)).text;
  // Inside a <script>, "</script>" in a string would end it.
  const inScript = (value) => JSON.stringify(value).replaceAll('<', '\\u003c');
  const html = path.join(out, 'page.html');
  writeFileSync(html, `<!doctype html><meta charset="utf-8"><body><pre id="out"></pre><script>
    window.report = (found) => {
      document.getElementById('out').textContent = encodeURIComponent(JSON.stringify(found));
    };
    const frame = document.createElement('iframe');
    frame.style.cssText = 'border:0;width:${Number(width)}px;height:844px';
    document.body.append(frame);
    const page = frame.contentDocument;
    page.open();
    page.write('<!doctype html><meta charset="utf-8"><div id="root"></div>');
    page.close();
    const add = (tag, text) => {
      page.body.append(Object.assign(page.createElement(tag), { textContent: text }));
    };
    add('style', ${inScript(file('.css'))});
    add('script', ${inScript(file('.js'))});
  </script></body>`);
  const dom = execFileSync(chromium, [
    '--headless', '--no-sandbox', '--disable-gpu', `--user-data-dir=${path.join(out, 'profile')}`,
    '--dump-dom', pathToFileURL(html).href,
  ], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout: 60_000 });
  const found = /<pre id="out">([^<]+)<\/pre>/.exec(dom);
  if (!found) throw new Error('the rows were never drawn');
  process.stdout.write(decodeURIComponent(found[1]));
} finally {
  rmSync(out, { recursive: true, force: true });
}
