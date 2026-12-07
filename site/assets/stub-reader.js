// Reads a pay stub entirely in the browser, shows what was found for review, then fills the
// year-end check form. Nothing is uploaded.
//   Digital PDFs: text and positions come straight from pdf.js (fast, exact).
//   Photos, screenshots and scanned PDFs: Tesseract OCR (self-hosted) reads the image first.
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
  const STATE_NAMES = { CA: 'California', NY: 'New York', NYC: 'New York City', NJ: 'New Jersey', MA: 'Massachusetts', IL: 'Illinois' };
  const fmt = (n) => '$' + Number(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  let pdfjs = null;
  async function loadPdfjs() {
    if (pdfjs) return pdfjs;
    pdfjs = await import('/assets/vendor/pdf.min.mjs');
    pdfjs.GlobalWorkerOptions.workerSrc = '/assets/vendor/pdf.worker.min.mjs';
    return pdfjs;
  }

  async function openPdf(file) {
    const lib = await loadPdfjs();
    return lib.getDocument({ data: new Uint8Array(await file.arrayBuffer()) }).promise;
  }

  async function pdfTextLines(doc) {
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

  // ---------- OCR (photos, screenshots, scans) ----------

  let tessWorker = null;
  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = src; el.onload = resolve; el.onerror = () => reject(new Error('load ' + src));
      document.head.appendChild(el);
    });
  }

  async function getOcr() {
    if (tessWorker) return tessWorker;
    if (!window.Tesseract) await loadScript('/assets/vendor/tesseract/tesseract.min.js');
    const base = location.origin + '/assets/vendor/tesseract';
    tessWorker = await window.Tesseract.createWorker('eng', 1, {
      workerPath: base + '/worker.min.js',
      corePath: base,
      langPath: base + '/lang',
      workerBlobURL: false,
      logger: (m) => {
        if (m.status === 'recognizing text' && typeof m.progress === 'number') {
          setWait(`Reading text from the image… ${Math.round(m.progress * 100)}%`);
        }
      },
    });
    return tessWorker;
  }

  // Scale large photos down (OCR gets slower, not better, past ~2400px) and small screenshots up.
  async function toCanvas(source) {
    const w = source.width, h = source.height;
    const target = Math.max(w, h) > 2400 ? 2400 / Math.max(w, h) : Math.max(w, h) < 1400 ? 1400 / Math.max(w, h) : 1;
    const c = document.createElement('canvas');
    c.width = Math.round(w * target); c.height = Math.round(h * target);
    const g = c.getContext('2d');
    g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
    g.imageSmoothingQuality = 'high';
    g.drawImage(source, 0, 0, c.width, c.height);
    return c;
  }

  async function imageToCanvas(file) {
    const bitmap = await createImageBitmap(file);
    return toCanvas(bitmap);
  }

  async function pdfPageToCanvas(doc) {
    const page = await doc.getPage(1);
    const vp = page.getViewport({ scale: 2.5 });
    const c = document.createElement('canvas');
    c.width = vp.width; c.height = vp.height;
    await page.render({ canvasContext: c.getContext('2d'), viewport: vp }).promise;
    return c;
  }

  async function ocrLines(canvas) {
    setWait('Loading text recognition (about 6 MB, first time only)…');
    const worker = await getOcr();
    setWait('Reading text from the image…');
    const { data } = await worker.recognize(canvas, { rotateAuto: true }, { blocks: true });
    const words = StubParse.wordsFromBlocks(data.blocks);
    return { lines: StubParse.fromOcrWords(words), textCount: words.length, confidence: data.confidence };
  }

  function setWait(text) {
    const el = review.querySelector('.review-wait');
    if (el) el.textContent = text;
    else show(`<p class="review-wait">${esc(text)}</p>`);
  }

  function show(html) {
    review.innerHTML = html;
    review.classList.remove('hidden');
  }

  function renderReview(r, fileName, viaOcr) {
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
    if (viaOcr) notes.push('This was read from an image, so check each number closely: text recognition can mistake digits like 5 and 6 or 1 and 7.');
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
    const isPdf = file.type === 'application/pdf' || /\.pdf$/i.test(file.name);
    const isImage = /^image\//.test(file.type) || /\.(png|jpe?g|webp|heic)$/i.test(file.name);
    if (!isPdf && !isImage) {
      show('<p class="review-error">Use a PDF, screenshot or photo of your pay stub, or type the numbers below.</p>');
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      show('<p class="review-error">That file is over 20 MB. Try a smaller photo or just the latest pay statement.</p>');
      return;
    }
    show('<p class="review-wait">Reading your pay stub…</p>');
    try {
      let result, viaOcr = false;
      if (isPdf) {
        const doc = await openPdf(file);
        result = await pdfTextLines(doc);
        if (result.textCount < 10) { viaOcr = true; result = await ocrLines(await pdfPageToCanvas(doc)); }
      } else {
        viaOcr = true;
        let canvas;
        try { canvas = await imageToCanvas(file); } catch (e) {
          show('<p class="review-error">Your browser can\'t open that image format. Take a screenshot instead, or save the photo as JPEG.</p>');
          return;
        }
        result = await ocrLines(canvas);
      }
      if (result.textCount < 10) {
        show('<p class="review-error">We couldn\'t find readable text. Try a sharper, well-lit photo taken straight on, or type the numbers below.</p>');
        return;
      }
      renderReview(StubParse.parse(result.lines), file.name, viaOcr);
    } catch (e) {
      show(`<p class="review-error">We couldn't read that file${isPdf ? '. If the PDF is password-protected, download an unprotected copy' : ''}. You can type the numbers below.</p>`);
    }
  });
})();
