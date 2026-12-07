// Browser test: loads every tool page in Chromium, fills sample inputs, and checks the result
// figure renders, nothing throws, and the page doesn't scroll sideways on a 375px phone.
//   node scripts/build.js && node test/e2e.mjs                    # serves public/ locally
//   BASE_URL=https://usebackbone.one node test/e2e.mjs            # against production
// Never submits a form: signups and reminders would write real records.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'public');

// Minimal static server for public/ with Vercel-style clean URLs (/w4 -> w4.html).
function serve() {
  const types = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css',
    '.svg': 'image/svg+xml', '.xml': 'application/xml', '.txt': 'text/plain', '.wasm': 'application/wasm', '.gz': 'application/gzip' };
  const server = http.createServer((req, res) => {
    const p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    const cands = p === '/' ? ['index.html'] : [p, p + '.html', path.join(p, 'index.html')];
    for (const c of cands) {
      const f = path.join(root, path.normalize(c));
      if (f.startsWith(root) && fs.existsSync(f) && fs.statSync(f).isFile()) {
        res.writeHead(200, { 'Content-Type': types[path.extname(f)] || 'application/octet-stream' });
        return fs.createReadStream(f).pipe(res);
      }
    }
    res.writeHead(404, { 'Content-Type': 'text/plain' }).end('not found');
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server)));
}

const iso = (d) => d.toISOString().slice(0, 10);
const daysFromNow = (n) => iso(new Date(Date.now() + n * 864e5));

// Fills the year-end check. Also used to seed localStorage for /report.
async function fillYearEnd(page) {
  await page.selectOption('#status', 'single');
  await page.selectOption('#state', 'CA');
  for (const [id, v] of [['ytdWages', '285000'], ['ytdFedWithheld', '58000'], ['ytdStateWithheld', '24000'],
    ['ytdSupplemental', '120000'], ['paychecksLeft', '1'], ['wagePerCheck', '6500'], ['fedPerCheck', '1300'],
    ['statePerCheck', '550'], ['priorYearTax', '52000']]) await page.fill('#' + id, v);
}

// Each page: how to fill it and where the result figure appears.
// /tools and /rsu/amazon have no calculator, so they check their content instead.
const PAGES = [
  { path: '/', fill: fillYearEnd },
  { path: '/w4', fill: async (p) => {
    await p.selectOption('#status', 'single');
    await p.selectOption('#state', 'CA');
    for (const [id, v] of [['wagePerCheck', '7200'], ['fedPerCheck', '1450'], ['statePerCheck', '600'], ['rsuVests', '150000'], ['priorYearTax', '52000']]) await p.fill('#' + id, v);
  } },
  { path: '/filing', result: '#summary .result-figure', fill: async (p) => {
    // Start clean (the page restores saved sales), then load the built-in example.
    await p.evaluate(() => localStorage.removeItem('backbone.filing.v1'));
    await p.reload();
    await p.click('#loadExample');
  } },
  { path: '/espp', fill: async (p) => {
    await p.fill('#offerDate', daysFromNow(-200));
    await p.fill('#purchaseDate', daysFromNow(-20));
    for (const [id, v] of [['offerFmv', '100'], ['purchaseFmv', '150'], ['pricePaid', '85'], ['shares', '100'], ['priceNow', '160']]) await p.fill('#' + id, v);
  } },
  { path: '/social-security', fill: async (p) => { await p.fill('#ss1', '8500'); await p.fill('#ss2', '6200'); } },
  { path: '/moved', fill: async (p) => {
    await p.fill('#grantDate', '2024-01-15');
    await p.fill('#moveDate', '2025-06-01');
    await p.fill('#vd1', '2026-01-15');
    await p.fill('#vv1', '40000');
  } },
  { path: '/reminders', fill: async (p) => {
    await p.fill('#salary', '200000');
    await p.fill('#vd1', daysFromNow(30));
    await p.fill('#vv1', '25000');
  } },
  { path: '/tools', check: async (p) => {
    const n = await p.locator('.tool-card').count();
    if (n < 6) throw new Error(`expected tool cards, found ${n}`);
  } },
  { path: '/rsu/amazon', check: async (p) => {
    const rows = await p.locator('.r-table tbody tr').count();
    if (rows < 3) throw new Error(`expected the RSU estimate table, found ${rows} rows`);
    const h1 = await p.textContent('h1');
    if (!/Amazon/.test(h1)) throw new Error(`unexpected heading: ${h1}`);
  } },
  { path: '/report', before: async (p, base) => { await p.goto(base + '/'); await fillYearEnd(p); }, check: async (p) => {
    const text = await p.textContent('#report');
    if (/Nothing to report yet/.test(text)) throw new Error('report did not pick up the year-end check');
    const sections = await p.locator('#report .r-section').count();
    if (sections < 3) throw new Error(`expected report sections, found ${sections}`);
  } },
];

async function main() {
  let server = null;
  let base = process.env.BASE_URL;
  if (!base) {
    if (!fs.existsSync(path.join(root, 'index.html'))) throw new Error('public/ is missing: run node scripts/build.js first');
    server = await serve();
    base = `http://127.0.0.1:${server.address().port}`;
  }
  base = base.replace(/\/$/, '');
  console.log('testing', base);

  const browser = await chromium.launch();
  let failed = 0;
  for (const pg of PAGES) {
    // Fresh context per page (clean localStorage); /report seeds its own in the same context.
    const context = await browser.newContext({ viewport: { width: 375, height: 800 } });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    try {
      if (pg.before) await pg.before(page, base);
      const res = await page.goto(base + pg.path, { waitUntil: 'load' });
      if (!res || !res.ok()) throw new Error(`HTTP ${res && res.status()}`);
      if (pg.fill) {
        await pg.fill(page);
        const sel = pg.result || '#out .result-figure';
        const fig = page.locator(sel).first();
        await fig.waitFor({ state: 'visible', timeout: 5000 });
        const t = (await fig.textContent()).trim();
        if (!t) throw new Error(`${sel} is empty`);
        pg.figure = t;
      }
      if (pg.check) await pg.check(page);
      const { sw, cw } = await page.evaluate(() => ({ sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth }));
      if (sw > cw) throw new Error(`horizontal overflow at 375px: scrollWidth ${sw} > ${cw}`);
      if (errors.length) throw new Error('page errors: ' + errors.join(' | '));
      console.log(`PASS  ${pg.path}${pg.figure ? `  (${pg.figure})` : ''}`);
    } catch (e) {
      failed++;
      console.log(`FAIL  ${pg.path}: ${e.message.split('\n')[0]}`);
    }
    await context.close();
  }
  await browser.close();
  if (server) server.close();
  if (failed) { console.log(`\n${failed} failing`); process.exit(1); }
  console.log('\nall passing');
}

main().catch((e) => { console.error(e); process.exit(1); });
