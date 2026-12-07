// Executable spec for the holiday effects' help topics
// (spectra/web/src/help/helpContent.ts): every `help_topic` that `twinkle`
// or `retro_chase` names in config/effect_params.json — the HelpLink the
// Initial Set tab draws beside that param — must be a real entry inside
// HELP_SECTIONS, not merely a substring somewhere in the file (a
// commented-out or differently formatted id would still satisfy a raw-text
// grep). Same discipline, and the same loadData() shape, as
// scripts/check_fish_help_topics.mjs.
//
// Run: node scripts/check_holiday_help_topics.mjs
import { mkdtempSync, writeFileSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const repo = dirname(dirname(fileURLToPath(import.meta.url)));
const web = join(repo, 'spectra/web');
const require = createRequire(join(web, 'package.json'));
const esbuild = require('esbuild');

let failures = 0;
const ok = (cond, msg) => {
  if (cond) console.log(`  ok ${msg}`);
  else { console.log(`  FAIL ${msg}`); failures += 1; }
};

function loadData(file, name) {
  const code = esbuild.transformSync(
    readFileSync(file, 'utf8'), { loader: 'ts', format: 'cjs' },
  ).code;
  const tmp = mkdtempSync(join(tmpdir(), `holiday-help-${name}-`));
  const outFile = join(tmp, 'out.cjs');
  writeFileSync(outFile, code);
  return require(outFile);
}

const { HELP_SECTIONS } = loadData(
  join(web, 'src/help/helpContent.ts'), 'help',
);
const knownIds = new Set();
for (const section of HELP_SECTIONS) {
  knownIds.add(section.id);
  for (const e of section.entries ?? []) knownIds.add(e.id);
  for (const sub of section.subsections ?? []) {
    knownIds.add(sub.id);
    for (const e of sub.entries ?? []) knownIds.add(e.id);
  }
}
const registry = JSON.parse(
  readFileSync(join(repo, 'config/effect_params.json'), 'utf8'),
);
const topics = new Set();
for (const effect of ['twinkle', 'retro_chase']) {
  for (const meta of Object.values(registry.effects[effect].params)) {
    if (meta.help_topic) topics.add(meta.help_topic);
  }
}
// The three the two effects are documented by. Named explicitly so that
// dropping a param's topic is caught, not just a typo in one.
for (const topic of ['holiday-twinkle', 'holiday-retro-chase',
                     'holiday-clump-gap']) {
  ok(topics.has(topic), `a holiday param links "${topic}"`);
}
for (const topic of [...topics].sort()) {
  ok(knownIds.has(topic), `"${topic}" is a real section/entry in HELP_SECTIONS`);
}

if (failures) {
  console.log(`\n${failures} FAILURE(S)`);
  process.exit(1);
}
console.log('\nALL OK');
