// The product a person reads is called Disco Lights; SPECTRA stays only as
// the code name programs read (Javi's ask, 2026-12-27: rename Spectra to
// Disco Lights for now, because the house avatar will be named Spectra —
// recorded as D9 in docs/SPECTRA_SPEC.md).
//
// This builds the three web apps exactly as production does (vite, each
// app's own config) but in memory, so no dist folder is written and the TV
// build's build-id file is never touched. It then reads every string the
// built JavaScript carries, plus each app's HTML shell and install manifest,
// and fails on any "Spectra" (any case) that is not one of the typed
// leftovers below: things a program reads, such as an address, a setting or
// a file name.
//
// The messages the Python side sends are read by the other half,
// scripts/check_disco_lights_name_python.py.
//
// Run: node scripts/check_disco_lights_name.mjs
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const web = join(repo, 'spectra/web');
const require = createRequire(join(web, 'package.json'));
const ts = require('typescript');
const { build } = await import(require.resolve('vite'));

// Every leftover the check allows, by kind. A name occurrence passes only
// when it lies inside a match of one of these patterns; anything else is
// text a person reads and must say Disco Lights.
const ALLOWED_LEFTOVERS = [
  { kind: 'address', why: 'web addresses keep /spectra/ and any host name in them',
    re: /https?:\/\/[^\s"'`)]+|\/spectra\b[^\s"'`)]*/gi },
  { kind: 'path', why: 'folder and file paths keep their names',
    re: /(?:[\w.-]+\/)+[\w.-]*spectra[\w.-]*|[\w.-]*spectra[\w.-]*(?:\/[\w.-]+)+/gi },
  { kind: 'file-or-unit', why: 'file names and the spectra.service unit keep their names',
    re: /[\w-]*spectra[\w-]*\.(?:py|md|json|ts|tsx|service)\b/gi },
  { kind: 'setting', why: 'every SPECTRA_ environment setting keeps its name',
    re: /\bSPECTRA_[A-Z0-9_]+/g },
  { kind: 'module', why: 'Python module paths in commands keep their names',
    re: /\bspectra(?:\.[a-z_]+)+\b/g },
  { kind: 'ha-entity', why: 'the master switch input_boolean.spectra_crew_access keeps its name',
    re: /input_boolean\.spectra_crew_access/g },
  { kind: 'spectra-service', why: 'the Spectra service (the loopback door the crew calls) keeps its name',
    re: /\bSpectra service\b/g },
  { kind: 'old-name', why: 'the Help note that tells an installed phone app\'s owner why its home-screen name still says Spectra',
    re: /\bThis app used to be called Spectra\./g },
  { kind: 'code-identifier', why: 'identifiers inside code strings, glued to other word characters',
    re: /\w+spectra\w*|spectra\w+/gi },
  { kind: 'quoted-identifier', why: 'a quoted one-word key inside a code string',
    re: /(['"`])[\w.-]*spectra[\w.-]*\1/gi },
];

// The name as a word: not inside a longer word such as "aspectRatio".
const NAME = /(?<![A-Za-z])spectra/gi;
// A whole string that is one token is a key a program reads (a query key, a
// storage key, a help topic id, the ownership record's owner value), never
// a sentence; the bare product word on its own is a label and still fails.
const IDENTIFIER = /^[\w.:/-]+$/;
const BARE_PRODUCT_WORD = /^(SPECTRA|Spectra)$/;

function strayNames(text) {
  const spans = [];
  for (const { kind, re } of ALLOWED_LEFTOVERS) {
    re.lastIndex = 0;
    let m;
    while ((m = re.exec(text))) {
      spans.push({ kind, start: m.index, end: m.index + m[0].length });
      if (m[0].length === 0) re.lastIndex += 1;
    }
  }
  const stray = [];
  const allowed = [];
  NAME.lastIndex = 0;
  let m;
  while ((m = NAME.exec(text))) {
    const hit = spans.find((s) => s.start <= m.index && m.index + m[0].length <= s.end);
    if (hit) allowed.push(hit.kind);
    else stray.push(m.index);
  }
  return { stray, allowed };
}

const failures = [];
const kinds = new Map();
const count = (kind) => kinds.set(kind, (kinds.get(kind) ?? 0) + 1);

function checkText(where, text, { keyword = false } = {}) {
  if (!NAME.test(text)) return;
  NAME.lastIndex = 0;
  if (keyword) { count('help-search-keywords'); return; }
  if (IDENTIFIER.test(text) && !BARE_PRODUCT_WORD.test(text)) { count('whole-string key'); return; }
  const { stray, allowed } = strayNames(text);
  allowed.forEach(count);
  for (const at of stray) {
    failures.push(`${where}: …${text.slice(Math.max(0, at - 60), at + 60).replace(/\s+/g, ' ')}…`);
  }
}

function checkJs(where, code) {
  const sf = ts.createSourceFile(where, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  const visit = (n) => {
    if (ts.isStringLiteralLike(n) || n.kind === ts.SyntaxKind.TemplateHead
      || n.kind === ts.SyntaxKind.TemplateMiddle || n.kind === ts.SyntaxKind.TemplateTail) {
      // Help search synonyms are hidden: they only widen what a search finds,
      // so the old name stays findable there.
      const p = n.parent;
      const keyword = p && ts.isPropertyAssignment(p) && p.initializer === n
        && p.name.getText(sf) === 'keywords';
      checkText(where, n.text, { keyword });
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
}

function checkHtml(where, html) {
  const title = (html.match(/<title>([^<]*)<\/title>/) || [])[1] ?? '';
  checkText(`${where} <title>`, title);
  for (const [, content] of html.matchAll(/<meta[^>]*\bcontent="([^"]*)"/g)) {
    checkText(`${where} <meta content>`, content);
  }
  return title;
}

// The configs name their roots relative to the working folder, as
// `npx vite build` run from spectra/web sees them.
process.chdir(web);

async function buildInMemory(configFile) {
  const out = await build({
    configFile: join(web, configFile),
    logLevel: 'silent',
    build: { write: false },
  });
  return Array.isArray(out) ? out : [out];
}

const titles = {};
for (const [app, configFile] of [['main', 'vite.config.ts'], ['tv', 'vite.tv.config.ts'], ['guest', 'vite.guest.config.ts']]) {
  const outputs = await buildInMemory(configFile);
  let chunks = 0;
  for (const o of outputs) {
    for (const item of o.output) {
      if (item.type === 'chunk') { checkJs(`${app}:${item.fileName}`, item.code); chunks += 1; }
      else if (item.fileName.endsWith('.html')) titles[app] = checkHtml(`${app}:${item.fileName}`, String(item.source));
      else if (item.fileName.endsWith('.js')) checkJs(`${app}:${item.fileName}`, String(item.source));
    }
  }
  if (chunks === 0) failures.push(`${app}: the build produced no JavaScript to read`);
}

const manifests = {};
for (const [app, file] of [['main', 'public/manifest.webmanifest'], ['guest', 'guest/public/manifest.webmanifest']]) {
  const m = JSON.parse(readFileSync(join(web, file), 'utf8'));
  manifests[app] = m;
  for (const key of ['name', 'short_name', 'description']) {
    if (m[key] != null) checkText(`${app}:${file} ${key}`, String(m[key]));
  }
}

// The names a phone shows for the installed app and a browser shows for
// the tab, typed from the ask rather than read back from the code.
const expect = [
  [titles.main, 'Disco Lights', 'main app <title>'],
  [titles.tv, 'Disco Lights TV', 'TV app <title>'],
  [manifests.main.name, 'Disco Lights', 'installed app name'],
  [manifests.main.short_name, 'Disco Lights', 'installed app short name'],
];
for (const [got, want, what] of expect) {
  if (got !== want) failures.push(`${what}: expected "${want}", found "${got}"`);
}
const appleTitle = (readFileSync(join(web, 'index.html'), 'utf8')
  .match(/apple-mobile-web-app-title" content="([^"]*)"/) || [])[1];
if (appleTitle !== 'Disco Lights') failures.push(`Apple home-screen title: expected "Disco Lights", found "${appleTitle}"`);

console.log('Allowed leftovers found, by kind:');
for (const [kind, n] of [...kinds.entries()].sort()) console.log(`  ${kind}: ${n}`);
if (failures.length) {
  console.log(`\n✗ ${failures.length} place(s) a person reads still say Spectra:`);
  for (const f of failures) console.log(`  ${f}`);
  process.exit(1);
}
console.log('\n✓ the built web, TV and guest apps say Disco Lights wherever a person reads the name');
