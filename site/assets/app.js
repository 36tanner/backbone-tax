// Backbone year-end check: form handling and result rendering.
// Tax math lives in tax.js (TrueUp); this file only reads inputs and renders.
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const FIELDS = [
    'status', 'state', 'ytdWages', 'ytdFedWithheld', 'ytdStateWithheld', 'ytdSupplemental',
    'paychecksLeft', 'wagePerCheck', 'fedPerCheck', 'statePerCheck', 'futureVests',
    'spouseWages', 'spouseFedWithheld', 'spouseStateWithheld', 'otherIncome', 'estPaid',
    'stateEstPaid', 'propertyTax', 'otherItemized', 'priorYearTax', 'priorYearAgiOver150k',
  ];
  const STORAGE_KEY = 'backbone.trueup.v1';
  // Payments and referral placements are controlled only by config.js (all off by default).
  const CONFIG = window.BACKBONE_CONFIG || {};
  const CHECKOUT_URL = CONFIG.PAYMENTS_ENABLED === true && CONFIG.REPORT_CHECKOUT_URL ? CONFIG.REPORT_CHECKOUT_URL : '';
  const STATE_NAMES = { CA: 'California', NY: 'New York', NYC: 'New York + NYC', NJ: 'New Jersey', MA: 'Massachusetts', IL: 'Illinois', none: '' };

  const parseMoney = (v) => {
    const x = parseFloat(String(v).replace(/[^0-9.]/g, ''));
    return Number.isFinite(x) ? x : 0;
  };
  const usd = (x) => '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const pct = (x) => {
    const p = x * 100;
    return (Number.isInteger(Math.round(p * 10) / 10) ? p.toFixed(0) : p.toFixed(1)) + '%';
  };
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  // ---------- Inputs ----------

  function readInputs() {
    const v = {};
    for (const id of FIELDS) {
      const el = $(id);
      if (!el) continue;
      if (el.type === 'checkbox') v[id] = el.checked;
      else if (el.tagName === 'SELECT') v[id] = el.value;
      else v[id] = parseMoney(el.value);
    }
    return v;
  }

  function formatMoneyInput(el) {
    const n = parseMoney(el.value);
    el.value = el.value.trim() === '' ? '' : n.toLocaleString('en-US', { maximumFractionDigits: 2 });
  }

  function restore() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); } catch (e) { /* storage unavailable */ }
    if (!saved) return;
    for (const id of FIELDS) {
      const el = $(id);
      if (!el || saved[id] === undefined) continue;
      if (el.type === 'checkbox') el.checked = !!saved[id];
      else if (el.tagName === 'SELECT') el.value = saved[id];
      else if (saved[id]) el.value = Number(saved[id]).toLocaleString('en-US');
    }
  }

  function persist(v) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(v)); } catch (e) { /* storage unavailable */ }
  }

  // ---------- Rendering ----------

  function balanceText(b) {
    return b >= 0 ? usd(b) + ' due' : usd(b) + ' refund';
  }

  function renderEmpty() {
    $('out').innerHTML =
      '<p class="result-label">Projected balance in April</p>' +
      '<p class="result-empty">Enter your year-to-date wages and withholding to see your projection.</p>';
  }

  let mathOpen = false;

  function render() {
    const v = readInputs();
    $('spouse').classList.toggle('hidden', v.status !== 'mfj');
    document.querySelectorAll('.st').forEach((el) => el.classList.toggle('hidden', v.state === 'none'));
    persist(v);

    if (!v.ytdWages) return renderEmpty();

    const r = TrueUp.compute(v);
    const F = r.federal;
    const S = r.state;
    const hasState = v.state !== 'none';
    const stateName = STATE_NAMES[v.state];
    const owe = Math.max(0, F.balance) + (hasState ? Math.max(0, S.balance) : 0);

    let html = '<p class="result-label">Projected balance in April</p>';
    if (owe < 100) {
      html += '<p class="result-figure">On track</p><p class="result-sub">Your withholding covers your projected tax.</p>';
    } else {
      html += `<p class="result-figure">${usd(owe)}</p><p class="result-sub">owed when you file in April 2027</p>`;
    }

    html += '<div class="split">' +
      `<div><p class="k">Federal</p><p class="v${F.balance < 0 ? ' refund' : ''}">${balanceText(F.balance)}</p></div>` +
      (hasState
        ? `<div><p class="k">${esc(stateName)}</p><p class="v${S.balance < 0 ? ' refund' : ''}">${balanceText(S.balance)}</p></div>`
        : '<div><p class="k">State</p><p class="v">None</p></div>') +
      '</div>';

    // What to do now
    if (F.balance > 0) {
      if (F.penaltyFree) {
        html += `<div class="callout ok"><strong>No federal penalty expected</strong>` +
          `<p>You've paid enough to meet the safe-harbor rule, so the ${usd(F.balance)} can wait until April 15.</p></div>`;
      } else {
        const need = F.safeHarborGap;
        const perCheck = need / Math.max(1, v.paychecksLeft);
        html += `<div class="callout warn"><strong>Pay ${usd(need)} federal to avoid a penalty</strong>` +
          (v.paychecksLeft > 0
            ? `<p><b>Best option:</b> add ${usd(perCheck)} of extra withholding to ${v.paychecksLeft > 1 ? 'each remaining paycheck' : 'your last paycheck'} (W-4, line 4c). Withholding counts as paid evenly through the year, so it clears the penalty completely.</p>`
            : '') +
          `<p><b>${v.paychecksLeft > 0 ? 'Otherwise' : 'Do this'}:</b> make an estimated payment through IRS Direct Pay by <b>January 15, 2027</b>. It covers the fourth quarter; a small penalty for earlier quarters may remain.</p></div>`;
      }
    }
    if (hasState && S.balance > 100) {
      html += `<div class="callout warn"><strong>${esc(stateName)}: about ${usd(S.balance)} short</strong>` +
        '<p>Add extra state withholding on your last paycheck, or make a state estimated payment by January 15, 2027.</p></div>';
    }

    // Referral placement (renders nothing unless AFFILIATES_ENABLED and an offer is configured)
    if (window.Offers) html += Offers.savingsHtml(CONFIG, owe);

    // The math
    const dedLabel = F.itemized
      ? `Itemized deduction<span class="note">State tax${v.state === 'CA' ? ', SDI' : ''}${v.propertyTax ? ', property tax' : ''}${v.otherItemized ? ', mortgage and charity' : ''}; state and local taxes capped at ${usd(TrueUp.saltCap(r.agi))}</span>`
      : 'Standard deduction';
    html += `<details class="math"${mathOpen ? ' open' : ''}><summary>The math</summary>` +
      '<table class="ledger"><caption>Federal</caption>' +
      `<tr><td>Wages${r.status === 'mfj' ? ' (both spouses)' : ''}</td><td>${usd(r.wages)}</td></tr>` +
      (r.agi > r.wages ? `<tr><td>Other income</td><td>${usd(r.agi - r.wages)}</td></tr>` : '') +
      `<tr><td>${dedLabel}</td><td>−${usd(F.deduction)}</td></tr>` +
      `<tr><td>Taxable income</td><td>${usd(F.taxable)}</td></tr>` +
      `<tr><td>Income tax</td><td>${usd(F.incomeTax)}</td></tr>` +
      `<tr><td>Additional Medicare tax (0.9%)</td><td>${usd(F.addlMedicareOwed)}</td></tr>` +
      `<tr><td>Withheld and paid<span class="note">Includes projected withholding through Dec 31</span></td><td>−${usd(F.withheld + F.estPaid)}</td></tr>` +
      `<tr class="total"><td>${F.balance >= 0 ? 'Balance due' : 'Refund'}</td><td>${usd(F.balance)}</td></tr>` +
      '</table>';
    if (hasState) {
      html += `<table class="ledger"><caption>${esc(stateName)}</caption>` +
        `<tr><td>Taxable income</td><td>${usd(S.taxable)}</td></tr>` +
        `<tr><td>Tax</td><td>${usd(S.tax)}</td></tr>` +
        `<tr><td>Withheld and paid</td><td>−${usd(S.withheld + v.stateEstPaid)}</td></tr>` +
        `<tr class="total"><td>${S.balance >= 0 ? 'Balance due' : 'Refund'}</td><td>${usd(S.balance)}</td></tr>` +
        '</table>';
    }
    const gap = 10000 * (F.rsuGapRate + (hasState ? S.rsuGapRate : 0));
    html += `<p class="why">Your top federal rate is ${pct(F.marginal)}${hasState ? `, plus ${pct(S.marginal)} ${esc(stateName)}` : ''}. ` +
      (gap > 0
        ? `Because RSUs are withheld at 22% federal${hasState ? ` and ${pct(TrueUp.STATES[v.state].supplementalRate)} state` : ''}, each $10,000 that vests leaves about ${usd(gap)} unpaid.`
        : 'Standard RSU withholding roughly matches your rate.') +
      (F.safeHarborTarget ? ` Safe-harbor target: ${usd(F.safeHarborTarget)}.` : ' Add last year\'s tax to check the safe-harbor rule.') +
      '</p></details>';

    html += '<div class="result-actions"><button class="btn secondary" type="button" id="printBtn">Save as PDF</button>' +
      '<a class="btn secondary" href="/w4">Fix my 2027 withholding</a></div>';

    html += reportOfferHtml();
    const complex = owe >= 20000 || r.agi >= 500000;
    if (complex) html += matchHtml(v.state, r.agi);

    $('out').innerHTML = html;
    $('out').querySelector('details.math').addEventListener('toggle', (e) => { mathOpen = e.currentTarget.open; });
    $('printBtn').addEventListener('click', () => {
      document.querySelectorAll('details.math').forEach((d) => { d.open = true; });
      window.print();
    });
    wireReportOffer();
    wireMatch();
  }

  // ---------- CPA match (only for complicated situations) ----------

  let matchState = 'closed'; // closed | open | done
  let matchCtx = { state: '', income: '' };

  function incomeBucket(agi) {
    if (agi < 250000) return 'under-250k';
    if (agi < 500000) return '250k-500k';
    if (agi < 1000000) return '500k-1m';
    return 'over-1m';
  }

  function matchHtml(state, agi) {
    matchCtx = { state, income: incomeBucket(agi) };
    let body;
    if (matchState === 'done') {
      body = '<p class="report-done">Thanks. We\'ll email you an introduction within two business days.</p>';
    } else if (matchState === 'open') {
      body = '<form id="matchForm" data-lead="client" data-source="year-end" novalidate>' +
        '<input class="hp" data-key="website" tabindex="-1" autocomplete="off" aria-hidden="true">' +
        `<input type="hidden" data-key="state" value="${esc(matchCtx.state)}"><input type="hidden" data-key="income" value="${matchCtx.income}">` +
        '<div class="fields">' +
        '<div class="field"><label for="mName">Name</label><input class="input" id="mName" data-key="name" autocomplete="name"></div>' +
        '<div class="field"><label for="mEmail">Email</label><input class="input" type="email" id="mEmail" data-key="email" autocomplete="email"></div>' +
        '<div class="field full"><label for="mSit">What\'s going on? <span class="opt">(optional)</span></label><textarea class="input" id="mSit" data-key="situation" rows="3" placeholder="RSUs at a public company, sold ESPP shares, moved from CA in June…"></textarea></div>' +
        '</div><button class="btn" type="submit">Request an introduction</button><p class="status report-note" role="status">Free to ask. We send your name, email and this note to one CPA who handles equity pay in your state. Nothing else from the calculator is shared.</p>' +
        (window.Offers && Offers.leadFeeDisclosure(CONFIG) ? `<p class="report-note">${esc(Offers.leadFeeDisclosure(CONFIG))}</p>` : '') + '</form>';
    } else {
      body = '<button class="btn secondary" type="button" id="matchBtn">Find a CPA who does equity pay</button>';
    }
    return '<section class="match"><h3>This is the kind of year a CPA pays for themselves</h3>' +
      '<p>Large RSU income, state rules and estimated payments are where mistakes get expensive.</p>' + body + '</section>';
  }

  function wireMatch() {
    const btn = $('matchBtn');
    if (btn) btn.addEventListener('click', () => { matchState = 'open'; render(); const n = $('mName'); if (n) n.focus(); });
    const f = $('matchForm');
    if (f && window.BackboneLead) {
      BackboneLead.wire(f);
      f.addEventListener('lead:done', () => { matchState = 'done'; });
    }
  }

  // ---------- Full-report interest (demand test before the paid report exists) ----------

  let reportState = 'closed'; // closed | open | done

  // Where the visitor came from, as a bare hostname (or a utm_source tag). Never the full URL.
  function referrerSource() {
    try {
      const utm = new URLSearchParams(location.search).get('utm_source');
      if (utm) return utm.toLowerCase().replace(/[^a-z0-9._-]/g, '').slice(0, 40) || 'direct';
      if (!document.referrer) return 'direct';
      const host = new URL(document.referrer).hostname.replace(/^www\./, '');
      return host && host !== location.hostname.replace(/^www\./, '') ? host.slice(0, 60) : 'direct';
    } catch (e) { return 'direct'; }
  }

  function track(event) {
    // Anonymous: event name, page path and referring site only. Never inputs, email or identity.
    const body = JSON.stringify({ event, page: location.pathname, source: referrerSource() });
    try {
      if (navigator.sendBeacon) navigator.sendBeacon('/api/track', new Blob([body], { type: 'application/json' }));
      else fetch('/api/track', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body, keepalive: true });
    } catch (e) { /* tracking is best-effort */ }
  }

  function reportOfferHtml() {
    const items = '<ul class="report-list">' +
      '<li>Your full 2026 federal and state return, projected line by line</li>' +
      '<li>An exact payment plan: how much, by when, and the cheapest way to pay</li>' +
      '<li>2027 W-4 settings so this doesn\'t happen again</li>' +
      '<li>A cost-basis worksheet for RSU and ESPP shares you sold</li>' +
      '</ul>';
    let action;
    if (reportState === 'done') {
      action = '<p class="report-done">Thanks. I\'ll email you when the report is ready.</p>';
    } else if (reportState === 'open') {
      action = '<p class="report-note" id="reportStatus" role="status">The paid report isn\'t available yet. Leave your email and I\'ll tell you when it is.</p>' +
        '<form id="reportForm" class="report-form" novalidate>' +
        '<input class="input" type="email" id="reportEmail" placeholder="you@company.com (optional)" autocomplete="email" aria-label="Email address (optional)">' +
        '<button class="btn" type="submit">Notify me</button></form>';
    } else if (CHECKOUT_URL) {
      action = `<a class="btn" id="reportBuy" href="${esc(CHECKOUT_URL)}">Get the full report · $49</a>`;
    } else {
      action = '<button class="btn" type="button" id="reportBtn">Get the full report · $49</button>';
    }
    const heading = CHECKOUT_URL ? 'Want the complete picture?' : 'Coming soon: the complete picture';
    return `<section class="report"><h3>${heading}</h3>${items}${action}</section>`;
  }

  function wireReportOffer() {
    const btn = $('reportBtn');
    if (btn) {
      btn.addEventListener('click', () => {
        track('report_click');
        reportState = 'open';
        render();
        const input = $('reportEmail');
        if (input) input.focus();
      });
    }
    const buy = $('reportBuy');
    if (buy) buy.addEventListener('click', () => track('report_click'));
    const form = $('reportForm');
    if (form) form.addEventListener('submit', onReportSignup);
  }

  async function onReportSignup(e) {
    e.preventDefault();
    const email = $('reportEmail').value.trim();
    const status = $('reportStatus');
    const btn = e.currentTarget.querySelector('button');
    if (!email) {
      // Email is optional: the click was already counted.
      status.textContent = 'No problem. Thanks for letting me know you\'re interested.';
      status.classList.remove('err');
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
      status.textContent = 'Enter a valid email address.';
      status.classList.add('err');
      return;
    }
    btn.disabled = true;
    status.classList.remove('err');
    status.textContent = 'Saving…';
    try {
      const res = await fetch('/api/subscribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, state: $('state').value, source: 'report', website: '' }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        track('report_signup');
        reportState = 'done';
        render();
        return;
      }
      status.textContent = data.error || 'Something went wrong. Please try again.';
    } catch (err) {
      status.textContent = 'Network error. Please try again.';
    }
    status.classList.add('err');
    btn.disabled = false;
  }

  // ---------- Mobile jump button ----------

  function syncJump() {
    const filled = parseMoney($('ytdWages').value) > 0;
    const below = $('out').getBoundingClientRect().top > window.innerHeight;
    $('jump').classList.toggle('show', filled && below);
  }

  // ---------- Email signup ----------

  async function onSignup(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const btn = form.querySelector('button');
    const status = $('signupStatus');
    const email = $('email').value.trim();
    status.classList.remove('err');
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) {
      status.textContent = 'Enter a valid email address.';
      status.classList.add('err');
      return;
    }
    btn.disabled = true;
    status.textContent = 'Saving…';
    try {
      const res = await fetch('/api/subscribe', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, state: $('state').value, source: 'trueup', website: $('website').value }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        status.textContent = "You're on the list. We'll email you before January 15.";
        form.reset();
      } else {
        status.textContent = data.error || 'Something went wrong. Please try again.';
        status.classList.add('err');
      }
    } catch (err) {
      status.textContent = 'Network error. Please try again.';
      status.classList.add('err');
    }
    btn.disabled = false;
  }

  // ---------- Wire up ----------

  restore();
  const form = $('calc');
  // Selects and checkboxes also fire `input`, so no separate `change` handler: re-rendering
  // on blur would replace result buttons mid-click.
  form.addEventListener('input', () => { render(); syncJump(); });
  form.querySelectorAll('.money .input').forEach((el) => el.addEventListener('blur', () => formatMoneyInput(el)));
  $('jump').addEventListener('click', () => $('out').scrollIntoView({ behavior: 'smooth', block: 'start' }));
  window.addEventListener('scroll', syncJump, { passive: true });
  $('signup').addEventListener('submit', onSignup);
  render();
  syncJump();
})();
