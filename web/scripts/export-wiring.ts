// Writes assets/wiring-{dark,light}.svg and the generated tables in docs/hardware.md from
// the same data the Build view uses. Run: npm run wiring (vite-node, which ships with vitest).
import { readFileSync, writeFileSync } from 'node:fs';
import { hardwareDocBlocks, spliceBlocks } from '../src/hwdoc';
import { wiringSvg } from '../src/wiring';

for (const theme of ['dark', 'light'] as const) {
  const out = new URL(`../../assets/wiring-${theme}.svg`, import.meta.url);
  writeFileSync(out, wiringSvg({ standalone: theme }) + '\n');
  console.log(`wrote ${out.pathname}`);
}
const doc = new URL('../../docs/hardware.md', import.meta.url);
writeFileSync(doc, spliceBlocks(readFileSync(doc, 'utf8'), hardwareDocBlocks()));
console.log(`updated ${doc.pathname}`);
