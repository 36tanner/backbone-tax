// End-to-end pay-stub reading: real PDFs -> pdf.js text extraction -> parser. Run: node test/stub.test.mjs
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';
import fs from 'node:fs';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const StubParse = require('../stub-parse.js');

async function extract(file) {
  const doc = await getDocument({ data: new Uint8Array(fs.readFileSync(file)), useSystemFonts: true }).promise;
  const items = [];
  for (let p = 1; p <= doc.numPages; p++) {
    const page = await doc.getPage(p);
    const tc = await page.getTextContent();
    const offset = (doc.numPages - p) * 10000; // keep pages in order when sorting by y
    for (const it of tc.items) items.push({ str: it.str, x: it.transform[4], y: it.transform[5] + offset, w: it.width });
  }
  return StubParse.groupLines(items);
}

let fail = 0;
function check(name, got, want) {
  const ok = got === want;
  if (!ok) fail++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}: got ${got}, want ${want}`);
}

const a = StubParse.parse(await extract(new URL('./fixtures/adp-ca.pdf', import.meta.url).pathname));
check('ADP ytd federal taxable', a.ytdWages, 276214.55);
check('ADP ytd federal withheld', a.ytdFedWithheld, 58113.40);
check('ADP ytd CA withheld (not SDI)', a.ytdStateWithheld, 24118.77);
check('ADP RSU ytd as supplemental', a.ytdSupplemental, 120000);
check('ADP per-check taxable', a.wagePerCheck, 6830.77);
check('ADP per-check federal', a.fedPerCheck, 1402.11);
check('ADP per-check state', a.statePerCheck, 598.40);
check('ADP pay date', a.payDate, '2026-12-04');
check('ADP frequency', a.frequency, 'biweekly');
check('ADP paychecks left', a.paychecksLeft, 1);
check('ADP state', a.state, 'CA');

const w = StubParse.parse(await extract(new URL('./fixtures/workday-nyc.pdf', import.meta.url).pathname));
check('Workday ytd FIT taxable', w.ytdWages, 291312.75);
check('Workday ytd federal withheld', w.ytdFedWithheld, 71980.22);
check('Workday state = NY + NYC', w.ytdStateWithheld, Math.round((19875.10 + 11720.45) * 100) / 100);
check('Workday supplemental = bonus + stock', w.ytdSupplemental, 105500);
check('Workday pay date', w.payDate, '2026-12-05');
check('Workday frequency', w.frequency, 'semimonthly');
check('Workday paychecks left', w.paychecksLeft, 1);
check('Workday state', w.state, 'NYC');

// Unit checks
check('amount with parens', StubParse.toAmount('(1,234.56)'), -1234.56);
check('not an amount', StubParse.toAmount('80.0x'), null);
check('semimonthly early Dec', StubParse.paychecksLeft('2026-12-05', 'semimonthly'), 1);
check('biweekly from Nov 6', StubParse.paychecksLeft('2026-11-06', 'biweekly'), 3);

console.log(fail ? `\n${fail} failing` : '\nall passing');
process.exit(fail ? 1 : 0);
