// OCR path: images -> Tesseract (same self-hosted model the site uses) -> parser.
// Run: node test/ocr.test.mjs   (slow: ~10-30s)
import { createWorker } from 'tesseract.js';
import { createRequire } from 'node:module';
import path from 'node:path';
const require = createRequire(import.meta.url);
const StubParse = require('../stub-parse.js');
const root = path.dirname(new URL(import.meta.url).pathname);
const langPath = path.join(root, '..', 'node_modules', '@tesseract.js-data', 'eng', '4.0.0_best_int');

const worker = await createWorker('eng', 1, { langPath, cachePath: '/tmp/claude-0/s/555080467467/scratchpad/tess-cache' });
const expect = {
  'adp-ca': { ytdWages: 276214.55, ytdFedWithheld: 58113.4, ytdStateWithheld: 24118.77, ytdSupplemental: 120000, fedPerCheck: 1402.11, payDate: '2026-12-04', frequency: 'biweekly', state: 'CA' },
  'workday-nyc': { ytdWages: 291312.75, ytdFedWithheld: 71980.22, ytdStateWithheld: 31595.55, ytdSupplemental: 105500, fedPerCheck: 2011.5, payDate: '2026-12-05', frequency: 'semimonthly', state: 'NYC' },
};
let total = 0, right = 0;
for (const name of Object.keys(expect)) {
  for (const variant of ['.png', '-photo.jpg']) {
    const file = path.join(root, 'fixtures', name + variant);
    const { data } = await worker.recognize(file, { rotateAuto: true }, { blocks: true });
    const r = StubParse.parse(StubParse.fromOcrWords(StubParse.wordsFromBlocks(data.blocks)));
    const misses = [];
    for (const [k, want] of Object.entries(expect[name])) {
      total++;
      const got = r[k];
      const ok = typeof want === 'number' ? Math.abs((got ?? NaN) - want) < 0.01 : got === want;
      if (ok) right++; else misses.push(`${k}: got ${got}, want ${want}`);
    }
    console.log(`${name}${variant}: ${Object.keys(expect[name]).length - misses.length}/${Object.keys(expect[name]).length}${misses.length ? '  MISSES ' + misses.join('; ') : ''}`);
  }
}
await worker.terminate();
console.log(`\nOCR field accuracy: ${right}/${total}`);
