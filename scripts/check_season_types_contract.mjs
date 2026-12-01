/** HOUSE SEASONS' whole-object-replace contract — POST /api/house/seasons
 * and the Seasons tab's save both send a COMPLETE Season, by design (not a
 * partial/PATCH update), so spectra/web/src/house/types.ts's Season /
 * ModeOverlay / SeasonWindow / DateAnchor / FlowOverlay interfaces must
 * carry every field spectra/models/season.py's matching Pydantic models
 * do, or a UI round-trip would silently drop one.
 *
 * Parses the REAL TypeScript AST (the `typescript` package, already a dev
 * dependency here) rather than grepping source text, so a renamed or
 * reshaped interface is caught structurally rather than by a brittle
 * string match.
 *
 * Prints {interfaceName: [fieldName, ...]} as JSON for each of the five
 * named interfaces; tests/test_season_types_contract.py drives this and
 * compares each set against the matching Python model's own fields.
 *
 * Run: node scripts/check_season_types_contract.mjs
 */
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const WEB_DIR = path.join(REPO, 'spectra/web');
// `typescript` lives in spectra/web/node_modules, not this script's own
// ancestry, so resolve it the way spectra/web's own code would.
const ts = createRequire(path.join(WEB_DIR, 'package.json'))('typescript');
const FILE = path.join(WEB_DIR, 'src/house/types.ts');
const WANTED = ['Season', 'ModeOverlay', 'SeasonWindow', 'DateAnchor', 'FlowOverlay'];

const text = readFileSync(FILE, 'utf8');
const source = ts.createSourceFile(FILE, text, ts.ScriptTarget.Latest, true);

const found = {};
function visit(node) {
  if (ts.isInterfaceDeclaration(node) && WANTED.includes(node.name.text)) {
    found[node.name.text] = node.members
      .filter(ts.isPropertySignature)
      .map((m) => m.name.getText(source));
  }
  ts.forEachChild(node, visit);
}
visit(source);

const missing = WANTED.filter((name) => !(name in found));
if (missing.length) {
  console.error(`missing interface(s) in ${FILE}: ${missing.join(', ')}`);
  process.exit(1);
}
console.log(JSON.stringify(found));
