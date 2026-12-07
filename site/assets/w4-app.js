// Backbone 2027 W-4 planner: form handling and rendering. Math lives in tax.js and w4.js.
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const FIELDS = [
    'status', 'state', 'wagePerCheck', 'checksPerYear', 'fedPerCheck', 'statePerCheck', 'rsuVests', 'bonus',
    'spouseWages', 'spouseFedWithheld', 'spouseStateWithheld', 'otherIncome', 'propertyTax', 'otherItemized',
    'priorYearTax', 'priorYearAgiOver150k', 'checksLeft',
  ];
  const STORAGE_KEY = 'backbone.w4.2027.v1';
  const STATE_NAMES = { CA: 'California', NY: 'New York', NYC: 'New York + NYC', NJ: 'New Jersey', MA: 'Massachusetts', IL: 'Illinois', none: '' };

  const parseMoney = (v) => {
    const x = parseFloat(String(v).replace(/[^0-9.]/g, ''));
    return Number.isFinite(x) ? x : 0;
  };
  const usd = (x) => '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const pct = (x) => Math.round(x * 100) + '%';
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function readInputs() {
    const v = {};
    for (const id of FIELDS) {
      const el = $(id);
      if (!el) continue;
      if (el.type === 'checkbox') v[id] = el.checked;
      else if (el.tagName === 'SELECT') v[id] = el.value;
      else v[id] = parseMoney(el.value);
    }
    v.checksPerYear = +v.checksPerYear;
    return v;
  }

  function restore() {
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); } catch (e) { /* storage unavailable */ }
    if (!saved) return;
    for (const id of FIELDS) {
      const el = $(id);
      if (!el || saved[id] === undefined) continue;
      if (el.type === 'checkbox') el.checked = !!saved[id];
      else if (el.tagName === 'SELECT') el.value = String(saved[id]);
      else if (saved[id]) el.value = Number(saved[id]).toLocaleString('en-US');
    }
  }

  function persist(v) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(v)); } catch (e) { /* storage unavailable */ }
  }

  function scheduleTable(caption, rows) {
    return `<table class="ledger"><caption>${esc(caption)}</caption>` +
      rows.map((q) => `<tr><td>${q.due}</td><td>${q.amount ? usd(q.amount) : '—'}</td></tr>`).join('') +
      '</table>';
  }

  let mathOpen = false;

  function render() {
    const v = readInputs();
    $('spouse').classList.toggle('hidden', v.status !== 'mfj');
    document.querySelectorAll('.st').forEach((el) => el.classList.toggle('hidden', v.state === 'none'));
    persist(v);

    if (!v.wagePerCheck) {
      $('out').innerHTML = '<p class="result-label">2027 W-4 line 4(c)</p>' +
        '<p class="result-empty">Enter your paycheck and expected RSUs to see your number.</p>';
      return;
    }

    const p = W4Plan.plan(v);
    const F = p.fed, S = p.state, R = p.result;
    const stateName = STATE_NAMES[v.state];
    const each = p.checksLeft === p.checks ? 'every paycheck' : `each of your last ${p.checksLeft} paychecks`;

    let html = '<p class="result-label">2027 W-4 line 4(c)</p>';
    if (F.extraPerCheck < 5) {
      html += '<p class="result-figure">$0 extra</p><p class="result-sub">Your current federal withholding covers your projected 2027 tax.</p>';
    } else {
      html += `<p class="result-figure">${usd(F.extraPerCheck)}</p><p class="result-sub">extra federal withholding, ${each}</p>`;
    }

    html += '<div class="split">' +
      `<div><p class="k">Federal, if you change nothing</p><p class="v${F.balance < 0 ? ' refund' : ''}">${F.balance >= 0 ? usd(F.balance) + ' due' : usd(F.balance) + ' refund'}</p></div>` +
      (S
        ? `<div><p class="k">${esc(stateName)}</p><p class="v${S.balance < 0 ? ' refund' : ''}">${S.balance >= 0 ? usd(S.balance) + ' due' : usd(S.balance) + ' refund'}</p></div>`
        : '<div><p class="k">State</p><p class="v">None</p></div>') +
      '</div>';

    if (F.balance > 100 && F.extraPerCheckSafeHarbor + 5 < F.extraPerCheck) {
      const rest = F.balance - F.extraPerCheckSafeHarbor * p.checksLeft;
      html += '<div class="callout ok"><strong>' +
        (F.extraPerCheckSafeHarbor < 5 ? 'No penalty even if you change nothing' : `Minimum to avoid a penalty: ${usd(F.extraPerCheckSafeHarbor)} per paycheck`) +
        '</strong>' +
        `<p>${F.usesPriorYear ? `Withholding at least ${usd(F.safeHarborTarget)} (${v.priorYearAgiOver150k ? '110' : '100'}% of your 2026 tax) is penalty-proof.` : `Withholding at least 90% of your 2027 tax is penalty-proof.`} ` +
        `You'd still owe about ${usd(rest)} in April 2028, but no interest or penalty on it.</p></div>`;
    }

    if (p.rsuElection) {
      const e = p.rsuElection;
      html += '<div class="callout alt"><strong>' +
        (e.covers ? `Or: elect ${pct(e.rateToElect)} federal withholding on your RSUs` : 'Or: elect 37% federal withholding on your RSUs') +
        '</strong>' +
        `<p>Many plans let you pick a higher rate in your brokerage account (Schwab, E*Trade, Fidelity). ` +
        (e.covers
          ? `At ${pct(e.rateToElect)} instead of 22%, your vests cover the gap and your paycheck stays the same.`
          : `That covers about ${usd(e.coveredAt37)} of the gap; put the rest on line 4(c): ${usd((F.balance - e.coveredAt37) / p.checksLeft)} per paycheck.`) +
        ' Not every employer allows it, so check before you count on it.</p></div>';
    }

    if (S && S.extraPerCheck >= 5) {
      html += `<div class="callout warn"><strong>${esc(stateName)}: add ${usd(S.extraPerCheck)} per paycheck</strong>` +
        `<p>Use the additional withholding line on form ${S.form}${v.state === 'NYC' ? ' (state and city lines together)' : ''}. Your employer's HR or payroll portal usually has it.</p></div>`;
    }

    if (F.balance < -500) {
      html += `<div class="callout ok"><strong>You're on pace for a ${usd(F.balance)} federal refund</strong>` +
        `<p>That's about ${usd(F.refundPerCheck)} per paycheck you could keep instead. A refund is fine if you like the forced savings; otherwise lower your withholding and rerun this.</p></div>`;
    }

    if (F.balance > 100) {
      html += '<details class="disclose"><summary>Rather pay quarterly estimates?</summary><div class="body">' +
        '<p>Pay through IRS Direct Pay on these dates. Withholding is simpler: it counts as paid evenly all year, so a late fix still works. Estimates only count from the day you pay.</p>' +
        scheduleTable('Federal, full balance', F.quarters) +
        (F.extraPerCheckSafeHarbor + 5 < F.extraPerCheck && F.extraPerCheckSafeHarbor >= 5 ? scheduleTable('Federal, penalty-safe minimum', F.safeHarborQuarters) : '') +
        (S && S.balance > 100 ? scheduleTable(`${stateName}${v.state === 'CA' ? ' (CA uses 30/40/0/30)' : ''}`, S.quarters) : '') +
        '</div></details>';
    }

    const dedLabel = R.federal.itemized ? 'Itemized deduction' : 'Standard deduction';
    html += `<details class="math"${mathOpen ? ' open' : ''}><summary>The math</summary>` +
      '<table class="ledger"><caption>2027 federal</caption>' +
      `<tr><td>Wages${R.status === 'mfj' ? ' (both spouses)' : ''}<span class="note">${p.checks} paychecks + RSUs + bonus</span></td><td>${usd(R.wages)}</td></tr>` +
      (R.agi > R.wages ? `<tr><td>Other income</td><td>${usd(R.agi - R.wages)}</td></tr>` : '') +
      `<tr><td>${dedLabel}</td><td>−${usd(R.federal.deduction)}</td></tr>` +
      `<tr><td>Taxable income</td><td>${usd(R.federal.taxable)}</td></tr>` +
      `<tr><td>Income tax + additional Medicare</td><td>${usd(R.federal.totalTax)}</td></tr>` +
      `<tr><td>Withheld at current settings<span class="note">Paychecks, plus 22% on RSUs and bonus</span></td><td>−${usd(R.federal.withheld)}</td></tr>` +
      `<tr class="total"><td>${F.balance >= 0 ? 'Short by' : 'Over by'}</td><td>${usd(F.balance)}</td></tr>` +
      '</table>';
    if (S) {
      html += `<table class="ledger"><caption>${esc(stateName)}</caption>` +
        `<tr><td>Tax</td><td>${usd(S.tax)}</td></tr>` +
        `<tr><td>Withheld at current settings</td><td>−${usd(S.withheld)}</td></tr>` +
        `<tr class="total"><td>${S.balance >= 0 ? 'Short by' : 'Over by'}</td><td>${usd(S.balance)}</td></tr>` +
        '</table>';
    }
    html += `<p class="why">Your top 2027 federal rate is ${pct(R.federal.marginal)}. ` +
      'Federal brackets use the IRS 2027 inflation adjustments; state brackets use 2026 tables until 2027 ones are published, which usually moves the result by a few dollars per paycheck.</p></details>';

    html += '<div class="result-actions"><button class="btn secondary" type="button" id="printBtn">Save as PDF</button></div>';

    $('out').innerHTML = html;
    $('out').querySelector('details.math').addEventListener('toggle', (e) => { mathOpen = e.currentTarget.open; });
    $('printBtn').addEventListener('click', () => {
      document.querySelectorAll('#out details').forEach((d) => { d.open = true; });
      window.print();
    });
  }

  function syncJump() {
    const filled = parseMoney($('wagePerCheck').value) > 0;
    const below = $('out').getBoundingClientRect().top > window.innerHeight;
    $('jump').classList.toggle('show', filled && below);
  }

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
        body: JSON.stringify({ email, state: $('state').value, source: 'w4', website: $('website').value }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        status.textContent = "Done. We'll email you before your first 2027 vest.";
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

  restore();
  const form = $('w4');
  form.addEventListener('input', () => { render(); syncJump(); });
  form.querySelectorAll('.money .input').forEach((el) => el.addEventListener('blur', () => {
    const n = parseMoney(el.value);
    el.value = el.value.trim() === '' ? '' : n.toLocaleString('en-US', { maximumFractionDigits: 2 });
  }));
  $('jump').addEventListener('click', () => $('out').scrollIntoView({ behavior: 'smooth', block: 'start' }));
  window.addEventListener('scroll', syncJump, { passive: true });
  $('signup').addEventListener('submit', onSignup);
  render();
  syncJump();
})();
