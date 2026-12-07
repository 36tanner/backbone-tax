// Reads a pay-stub PDF entirely in the browser (pdf.js), shows what was found for review,
// then fills the year-end check form. Nothing is uploaded.
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const input = $('stubFile');
  const review = $('stubReview');
  if (!input || !review) return;

  const LABELS = [
    ['ytdWages', 'Federal taxable wages, YTD', true],
    ['ytdFedWithheld', 'Federal income tax withheld, YTD', true],
    ['ytdStateWithheld', 'State income tax withheld, YTD', true],
    ['ytdSupplemental', 'RSU and bonus income, YTD', true],
    ['wagePerCheck', 'Taxable wages this paycheck', true],
    ['fedPerCheck', 'Federal withheld this paycheck', true],
    ['statePerCheck', 'State withheld this paycheck', true],
    ['paychecksLeft', 'Paychecks left this year', false],
  ];
  const STATE_NAMES = { CA: 'California', NY: 'New York', NYC: 'New York City' };
  const fmt = (n) => '$' + Number(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  let pdfjs = null;
  async function loadPdfjs() {
    if (pdfjs) return pdfjs;
    pdfjs = await import('/assets/vendor/pdf.min.mjs');
    pdfjs.GlobalWorkerOptions.workerSrc = '/assets/vendor/pdf.worker.min.mjs';
    return pdfjs;
  }

  async function extractLines(file) {
    const lib = await loadPdfjs();
    const doc = await lib.getDocument({ data: new Uint8Array(await file.arrayBuffer()) }).promise;
    const items = [];
    const pages = Math.min(doc.numPages, 3); // pay stubs are 1-2 pages; ignore long attachments
    for (let p = 1; p <= pages; p++) {
      const page = await doc.getPage(p);
      const tc = await page.getTextContent();
      const offset = (pages - p) * 10000;
      for (const it of tc.items) items.push({ str: it.str, x: it.transform[4], y: it.transform[5] + offset, w: it.width });
    }
    return { lines: StubParse.groupLines(items), textCount: items.filter((i) => i.str.trim()).length };
  }

  function show(html) {
    review.innerHTML = html;
    review.classList.remove('hidden');
  }

  function renderReview(r, fileName) {
    const rows = LABELS.map(([k, label, money]) => {
      const v = r[k];
      const has = v !== null && v !== undefined;
      return `<tr class="${has ? '' : 'missing'}"><td>${label}</td><td>${has ? (money ? fmt(v) : v) : 'Not found'}</td></tr>`;
    }).join('');
    const found = LABELS.filter(([k]) => r[k] !== null && r[k] !== undefined).length;
    const notes = [];
    if (r.state) notes.push(`State: ${STATE_NAMES[r.state]}.`);
    if (r.payDate) notes.push(`Pay date ${r.payDate}${r.frequency ? `, paid ${r.frequency}` : ''}.`);
    if (r.perCheckIncludesRsu) notes.push('RSUs vested on this paycheck, so the per-paycheck amounts are higher than a normal check. Adjust them to a regular paycheck.');
    if (!r.columnsDetected) notes.push('We couldn\'t find the "Current" and "YTD" column headers, so double-check which column each number came from.');
    if (r.ytdWages === null && r.grossYtd) notes.push(`We didn't find federal taxable wages. Gross pay YTD is ${fmt(r.grossYtd)}; taxable wages are usually lower after 401(k) and health deductions.`);

    show(`<div class="review-head"><strong>Found ${found} of ${LABELS.length} numbers in ${esc(fileName)}</strong>` +
      `<p>Check them against your pay stub before using them.</p></div>` +
      `<table class="ledger">${rows}</table>` +
      (notes.length ? `<p class="why">${notes.map(esc).join(' ')}</p>` : '') +
      `<div class="review-actions"><button class="btn" type="button" id="stubUse"${found ? '' : ' disabled'}>Fill in these numbers</button>` +
      `<button class="btn secondary" type="button" id="stubCancel">Cancel</button></div>`);

    $('stubUse').addEventListener('click', () => apply(r));
    $('stubCancel').addEventListener('click', reset);
  }

  function apply(r) {
    for (const [k, , money] of LABELS) {
      const el = $(k);
      const v = r[k];
      if (!el || v === null || v === undefined) continue;
      el.value = money ? Number(v).toLocaleString('en-US', { maximumFractionDigits: 2 }) : String(v);
    }
    if (r.state && $('state')) $('state').value = r.state;
    $('calc').dispatchEvent(new Event('input', { bubbles: true }));
    show('<p class="review-done">Filled in from your pay stub. Review the numbers below, then fill in anything that was missing.</p>');
  }

  function reset() {
    review.classList.add('hidden');
    review.innerHTML = '';
    input.value = '';
  }

  input.addEventListener('change', async () => {
    const file = input.files && input.files[0];
    if (!file) return;
    if (file.type && file.type !== 'application/pdf') {
      show('<p class="review-error">That\'s not a PDF. Download your pay stub as a PDF from your payroll portal (ADP, Workday, Gusto and others all offer this), or type the numbers below.</p>');
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      show('<p class="review-error">That file is over 10 MB, which is unusual for a pay stub. Try downloading just the latest pay statement.</p>');
      return;
    }
    show('<p class="review-wait">Reading your pay stub…</p>');
    try {
      const { lines, textCount } = await extractLines(file);
      if (textCount < 10) {
        show('<p class="review-error">This PDF looks like a scan or photo, so there\'s no text for us to read. Download the original PDF from your payroll portal, or type the numbers below.</p>');
        return;
      }
      renderReview(StubParse.parse(lines), file.name);
    } catch (e) {
      show('<p class="review-error">We couldn\'t read that PDF. If it\'s password-protected, download an unprotected copy, or type the numbers below.</p>');
    }
  });
})();
