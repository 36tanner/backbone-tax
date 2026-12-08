// Backbone filing guide: cost-basis corrections for RSU and ESPP sales.
// Math lives in basis.js (Basis). Inputs are re-rendered only when sales are added or removed,
// so typing never loses focus; results update in place.
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const STORAGE_KEY = 'backbone.filing.v1';

  const FIELDS = {
    RSU: [
      { k: 'shares', label: 'Shares sold', num: true, ph: '40' },
      { k: 'proceeds', label: 'Proceeds (1099-B box 1d)', money: true, ph: '5,990' },
      { k: 'vestDate', label: 'Date vested (box 1b)', date: true },
      { k: 'saleDate', label: 'Date sold (box 1c)', date: true },
      { k: 'vestPrice', label: 'Value per share at vest', money: true, ph: '150.00', help: 'From your broker\'s supplemental statement.' },
      { k: 'reportedBasis', label: 'Cost basis on 1099-B (box 1e)', money: true, ph: '0', help: 'Enter 0 if it\'s blank.' },
    ],
    ESPP: [
      { k: 'shares', label: 'Shares sold', num: true, ph: '100' },
      { k: 'proceeds', label: 'Proceeds (1099-B box 1d)', money: true, ph: '5,500' },
      { k: 'offeringDate', label: 'Offering (grant) date', date: true },
      { k: 'purchaseDate', label: 'Purchase date', date: true },
      { k: 'saleDate', label: 'Date sold', date: true },
      { k: 'discount', label: 'Plan discount', pct: true, ph: '15', def: '15' },
      { k: 'offeringPrice', label: 'Share price on offering date', money: true, ph: '40.00' },
      { k: 'purchaseFmv', label: 'Share price on purchase date', money: true, ph: '50.00' },
      { k: 'purchasePrice', label: 'Price you paid per share', money: true, ph: '34.00' },
      { k: 'reportedBasis', label: 'Cost basis on 1099-B (box 1e)', money: true, ph: '3,400' },
    ],
  };

  const EXAMPLE = [
    { type: 'RSU', shares: '40', proceeds: '5,990', vestDate: '2026-03-15', saleDate: '2026-03-15', vestPrice: '150', reportedBasis: '0' },
    { type: 'ESPP', shares: '100', proceeds: '5,500', offeringDate: '2025-07-01', purchaseDate: '2025-12-31', saleDate: '2026-06-30', discount: '15', offeringPrice: '40', purchaseFmv: '50', purchasePrice: '34', reportedBasis: '3,400' },
  ];

  let lots = [];
  let bracket = '0.32';
  let nextId = 1;

  const num = (v) => { const x = parseFloat(String(v ?? '').replace(/[^0-9.\-]/g, '')); return Number.isFinite(x) ? x : 0; };
  const usd = (x, cents) => (x < 0 ? '−' : '') + '$' + Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: cents ? 2 : 0 });
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // ---------- State ----------

  function save() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify({ lots, bracket })); } catch (e) { /* storage unavailable */ }
  }

  function load() {
    try {
      const s = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
      if (s && Array.isArray(s.lots)) { lots = s.lots.map((l) => ({ ...l, id: nextId++ })); bracket = s.bracket || bracket; }
    } catch (e) { /* storage unavailable */ }
  }

  function addLot(type, values) {
    const lot = { id: nextId++, type };
    for (const f of FIELDS[type]) lot[f.k] = values && values[f.k] !== undefined ? values[f.k] : (f.def || '');
    lots.push(lot);
  }

  // ---------- Inputs ----------

  function fieldHtml(lot, f) {
    const id = `l${lot.id}-${f.k}`;
    const val = esc(lot[f.k]);
    let input;
    if (f.date) input = `<input class="input" type="date" id="${id}" data-k="${f.k}" value="${val}">`;
    else if (f.money) input = `<div class="money"><input class="input" id="${id}" data-k="${f.k}" inputmode="decimal" placeholder="${f.ph || ''}" value="${val}"></div>`;
    else if (f.pct) input = `<div class="pct"><input class="input" id="${id}" data-k="${f.k}" inputmode="decimal" placeholder="${f.ph || ''}" value="${val}"></div>`;
    else input = `<input class="input" id="${id}" data-k="${f.k}" inputmode="decimal" placeholder="${f.ph || ''}" value="${val}">`;
    return `<div class="field"><label for="${id}">${f.label}</label>${input}${f.help ? `<span class="help">${f.help}</span>` : ''}</div>`;
  }

  function renderLots() {
    const wrap = $('lots');
    if (!lots.length) {
      wrap.innerHTML = '<div class="panel empty-lots"><p>Add each sale from your 1099-B. Not sure what it looks like? <button type="button" class="linklike" id="loadExample">Load an example</button>.</p></div>';
      $('loadExample').addEventListener('click', () => { EXAMPLE.forEach((e) => addLot(e.type, e)); renderLots(); update(); });
      return;
    }
    wrap.innerHTML = lots.map((lot, i) => `
      <section class="panel lot" data-id="${lot.id}">
        <div class="step">
          <div class="step-head">
            <span class="step-num">${String(i + 1).padStart(2, '0')}</span>
            <h2 class="step-title">${lot.type === 'RSU' ? 'RSU sale' : 'ESPP sale'}</h2>
            <button type="button" class="linklike remove" data-remove="${lot.id}" aria-label="Remove sale ${i + 1}">Remove</button>
          </div>
          <div class="fields">${FIELDS[lot.type].map((f) => fieldHtml(lot, f)).join('')}</div>
        </div>
        <div class="lot-result" id="r${lot.id}"></div>
      </section>`).join('');
  }

  // ---------- Results ----------

  function compute(lot) {
    const v = {};
    for (const f of FIELDS[lot.type]) v[f.k] = f.date ? lot[f.k] : num(lot[f.k]);
    if (lot.type === 'ESPP') v.discount = v.discount / 100;
    const ready = v.shares > 0 && v.proceeds > 0 && (lot.type === 'RSU'
      ? v.vestPrice > 0 && lot.vestDate && lot.saleDate
      : v.purchasePrice > 0 && v.purchaseFmv > 0 && lot.purchaseDate && lot.saleDate && lot.offeringDate && v.offeringPrice > 0);
    if (!ready) return null;
    return lot.type === 'RSU' ? Basis.rsu(v) : Basis.espp(v);
  }

  function lotResultHtml(r) {
    if (!r) return '<p class="lot-pending">Fill in the fields above to check this sale.</p>';
    const term = r.longTerm === null ? '' : (r.longTerm ? 'Long-term' : 'Short-term');
    let head;
    if (r.needsFix) {
      head = `<div class="callout warn"><strong>Your 1099-B basis is ${r.adjustment < 0 ? 'too low' : 'too high'}</strong>` +
        `<p>It shows ${usd(r.reportedBasis, true)}. Your correct basis is <b>${usd(r.correctBasis, true)}</b>. ` +
        (r.overstatedGain > 0 ? `Filed as-is, you'd report ${usd(r.overstatedGain, true)} of gain that isn't real.` : 'Filed as-is, you\'d understate your gain.') + '</p></div>';
    } else {
      head = `<div class="callout ok"><strong>Your 1099-B basis looks right</strong><p>Correct basis ${usd(r.correctBasis, true)}. Enter the form as printed.</p></div>`;
    }
    const espp = r.type === 'ESPP'
      ? `<tr><td>Sale type</td><td>${r.qualifying ? 'Qualifying' : 'Disqualifying'}</td></tr><tr><td>Ordinary income (should be on your W-2)</td><td>${usd(r.ordinaryIncome, true)}</td></tr>`
      : '';
    const form = r.needsFix
      ? `<table class="ledger f8949"><caption>Form 8949, Part ${r.part || '?'} (${term.toLowerCase() || 'holding period unknown'})</caption>
          <tr><td>(d) Proceeds</td><td>${usd(r.proceeds, true)}</td></tr>
          <tr><td>(e) Cost basis as reported</td><td>${usd(r.reportedBasis, true)}</td></tr>
          <tr><td>(f) Code</td><td>B</td></tr>
          <tr><td>(g) Adjustment</td><td>${usd(r.adjustment, true)}</td></tr>
          <tr class="total"><td>(h) Gain or loss</td><td>${usd(r.gain, true)}</td></tr>
        </table>`
      : '';
    return head +
      `<table class="ledger"><tr><td>Holding period</td><td>${term || 'Check dates'}</td></tr>${espp}` +
      `<tr><td>Correct basis</td><td>${usd(r.correctBasis, true)}</td></tr><tr class="total"><td>Real gain or loss</td><td>${usd(r.gain, true)}</td></tr></table>` +
      form +
      `<p class="why">${r.notes.map(esc).join(' ')}</p>`;
  }

  function update() {
    const results = lots.map((lot) => {
      const r = compute(lot);
      const el = $(`r${lot.id}`);
      if (el) el.innerHTML = lotResultHtml(r);
      return r;
    });
    const done = results.filter(Boolean);
    renderSummary(done);
    save();
  }

  function ltRate(b) { return b >= 0.35 ? 0.20 : b >= 0.12 ? 0.15 : 0; }

  function renderSummary(done) {
    const s = $('summary');
    if (!done.length) {
      s.innerHTML = '<p class="result-label">Tax you\'d overpay</p><p class="result-empty">Add a sale to see whether your 1099-B needs a correction.</p>';
      return;
    }
    const b = parseFloat(bracket);
    let overST = 0, overLT = 0;
    for (const r of done) if (r.needsFix && r.overstatedGain > 0) (r.longTerm ? (overLT += r.overstatedGain) : (overST += r.overstatedGain));
    const saved = Math.round(overST * b + overLT * ltRate(b));
    const fixes = done.filter((r) => r.needsFix).length;
    s.innerHTML =
      `<p class="result-label">Tax you'd overpay by filing as-is</p>` +
      `<p class="result-figure">${fixes ? '≈ ' + usd(saved) : '$0'}</p>` +
      `<p class="result-sub">${fixes ? `${fixes} of ${done.length} sale${done.length > 1 ? 's' : ''} need${fixes === 1 ? 's' : ''} a basis correction` : 'Your 1099-B basis looks right for every sale entered'}</p>` +
      `<div class="split"><div><p class="k">Phantom short-term gain</p><p class="v">${usd(overST)}</p></div><div><p class="k">Phantom long-term gain</p><p class="v">${usd(overLT)}</p></div></div>` +
      `<div class="field bracket"><label for="bracket">Your federal tax bracket</label><select class="select" id="bracket">` +
      ['0.12', '0.22', '0.24', '0.32', '0.35', '0.37'].map((x) => `<option value="${x}"${x === bracket ? ' selected' : ''}>${Math.round(x * 100)}%</option>`).join('') +
      `</select><span class="help">Federal only. Short-term gains use your bracket; long-term use ${Math.round(ltRate(b) * 100)}%.</span></div>` +
      (fixes ? '<a class="side-link" href="#steps">How to enter the correction</a>' : '') +
      (window.Offers ? Offers.taxSoftwareHtml(window.BACKBONE_CONFIG) : '');
    $('bracket').addEventListener('change', (e) => { bracket = e.target.value; update(); });
  }

  // ---------- Events ----------

  $('lots').addEventListener('input', (e) => {
    const k = e.target.dataset.k;
    const card = e.target.closest('.lot');
    if (!k || !card) return;
    const lot = lots.find((l) => l.id === +card.dataset.id);
    if (lot) { lot[k] = e.target.value; update(); }
  });
  $('lots').addEventListener('click', (e) => {
    const id = e.target.dataset && e.target.dataset.remove;
    if (!id) return;
    lots = lots.filter((l) => l.id !== +id);
    renderLots(); update();
  });
  $('lots').addEventListener('focusout', (e) => {
    const el = e.target;
    if (el.closest && el.closest('.money') && el.value.trim() !== '') el.value = num(el.value).toLocaleString('en-US', { maximumFractionDigits: 2 });
  });
  $('addRsu').addEventListener('click', () => { addLot('RSU'); renderLots(); update(); focusLast(); });
  $('addEspp').addEventListener('click', () => { addLot('ESPP'); renderLots(); update(); focusLast(); });

  function focusLast() {
    const cards = document.querySelectorAll('.lot');
    const first = cards.length && cards[cards.length - 1].querySelector('input');
    if (first) first.focus();
  }

  // Signup (shared endpoint, tagged as filing interest)
  $('signup').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.currentTarget, btn = form.querySelector('button'), status = $('signupStatus');
    const email = $('email').value.trim();
    status.classList.remove('err');
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) { status.textContent = 'Enter a valid email address.'; status.classList.add('err'); return; }
    btn.disabled = true; status.textContent = 'Saving…';
    try {
      const res = await fetch('/api/subscribe', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, state: '', source: 'filing', website: $('website').value }) });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) { status.textContent = "You're on the list. We'll email you in February."; form.reset(); }
      else { status.textContent = data.error || 'Something went wrong. Please try again.'; status.classList.add('err'); }
    } catch (err) { status.textContent = 'Network error. Please try again.'; status.classList.add('err'); }
    btn.disabled = false;
  });

  load();
  renderLots();
  update();
})();
