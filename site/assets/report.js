// The full report: assembled in the browser from the year-end check, filing guide and W-4 planner.
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const read = (k) => { try { return JSON.parse(localStorage.getItem(k) || 'null'); } catch (e) { return null; } };
  const usd = (x) => (x < 0 ? '−' : '') + '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const usd2 = (x) => (x < 0 ? '−' : '') + '$' + Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const pct = (x) => (Math.round(x * 1000) / 10) + '%';
  const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const num = (v) => { const x = parseFloat(String(v ?? '').replace(/[^0-9.\-]/g, '')); return Number.isFinite(x) ? x : 0; };
  const STATE_NAMES = { CA: 'California', NY: 'New York', NYC: 'New York + NYC', NJ: 'New Jersey', MA: 'Massachusetts', IL: 'Illinois', none: 'No state income tax' };
  const PAY_STATE = {
    CA: 'FTB Web Pay (ftb.ca.gov), Form 540-ES voucher 4',
    NY: 'NY Online Services (tax.ny.gov), Form IT-2105', NYC: 'NY Online Services (tax.ny.gov), Form IT-2105 (covers NYC tax)',
    NJ: 'NJ Online Payment (nj.gov/treasury/taxation), Form NJ-1040-ES',
    MA: 'MassTaxConnect (mass.gov), Form 1-ES', IL: 'MyTax Illinois (tax.illinois.gov), Form IL-1040-ES',
  };
  const row = (a, b, note, cls) => `<tr${cls ? ` class="${cls}"` : ''}><td>${a}${note ? `<span class="note">${note}</span>` : ''}</td><td>${b}</td></tr>`;

  const v = read('backbone.trueup.v1');
  const filing = read('backbone.filing.v1');
  const today = new Date().toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric' });

  if (!v || !v.ytdWages) {
    $('report').innerHTML = '<section class="r-section"><h1>Nothing to report yet</h1><p>Fill in the <a href="/">year-end check</a> on this device first. The report is built from those numbers, plus any sales you entered in the <a href="/filing">filing guide</a>.</p></section>';
    $('printReport').classList.add('hidden');
    return;
  }

  const r = TrueUp.compute(v);
  const F = r.federal, S = r.state, hasState = v.state !== 'none';
  const sn = STATE_NAMES[v.state];
  let html = '';

  // ---------- 1. Summary ----------
  const owe = Math.max(0, F.balance) + (hasState ? Math.max(0, S.balance) : 0);
  html += '<header class="r-head"><p class="eyebrow">Backbone · 2026 equity tax report</p>' +
    `<h1>${owe < 100 ? 'You\'re on track for 2026' : `About ${usd(owe)} due in April 2027`}</h1>` +
    `<p class="r-meta">${v.status === 'mfj' ? 'Married filing jointly' : 'Single'} · ${esc(sn)} · Prepared ${today}</p></header>`;

  const actions = [];
  if (F.balance > 0 && !F.penaltyFree) actions.push(`<b>By January 15, 2027:</b> pay ${usd(F.safeHarborGap)} federal (extra withholding on your last paycheck, or IRS Direct Pay, Form 1040-ES voucher 4). This meets the safe-harbor rule, so there's no underpayment penalty.`);
  if (F.balance > 0) actions.push(`<b>By April 15, 2027:</b> pay the remaining ${usd(F.balance - (F.penaltyFree ? 0 : F.safeHarborGap))} federal with your return.`);
  if (hasState && S.balance > 100) actions.push(`<b>${esc(sn)}:</b> about ${usd(S.balance)} due. Paying by January 15 through ${esc(PAY_STATE[v.state])} avoids most state underpayment interest.`);
  if (F.balance < -100) actions.push(`<b>Federal refund</b> of about ${usd(-F.balance)} expected. Consider lowering 2027 withholding (section 4).`);
  actions.push('<b>January:</b> set your 2027 withholding (section 4) so next year doesn\'t repeat this.');
  if (filing && filing.lots && filing.lots.length) actions.push('<b>When you file:</b> correct the cost basis on the sales in section 5, or you\'ll pay tax twice on that income.');

  html += '<section class="r-section"><h2>1. What to do</h2><div class="r-split">' +
    `<div><p class="k">Federal</p><p class="v">${F.balance >= 0 ? usd(F.balance) + ' due' : usd(-F.balance) + ' refund'}</p></div>` +
    `<div><p class="k">${hasState ? esc(sn) : 'State'}</p><p class="v">${hasState ? (S.balance >= 0 ? usd(S.balance) + ' due' : usd(-S.balance) + ' refund') : 'None'}</p></div>` +
    `<div><p class="k">Penalty risk</p><p class="v">${F.balance <= 0 || F.penaltyFree ? 'None' : 'Yes, fixable'}</p></div></div>` +
    `<ol class="r-actions">${actions.map((a) => `<li>${a}</li>`).join('')}</ol></section>`;

  // ---------- 2. Federal ----------
  const remaining = num(v.paychecksLeft) * num(v.wagePerCheck);
  let prev = 0, bracketRows = '';
  for (const [top, rate] of TrueUp.FED.brackets[r.status]) {
    if (F.taxable <= prev) break;
    const amt = Math.min(F.taxable, top) - prev;
    bracketRows += row(`${pct(rate)} on ${usd(amt)}`, usd(amt * rate));
    prev = top;
  }
  html += '<section class="r-section"><h2>2. Federal, line by line</h2><table class="ledger">' +
    row('Wages to date', usd(num(v.ytdWages)), 'Federal taxable wages from your latest pay stub') +
    (remaining ? row('Remaining paychecks', usd(remaining), `${num(v.paychecksLeft)} × ${usd(num(v.wagePerCheck))}`) : '') +
    (num(v.futureVests) ? row('RSUs still vesting', usd(num(v.futureVests))) : '') +
    (r.status === 'mfj' && num(v.spouseWages) ? row('Spouse wages', usd(num(v.spouseWages))) : '') +
    (num(v.otherIncome) ? row('Interest, dividends, short-term gains', usd(num(v.otherIncome))) : '') +
    row('Total income', usd(r.agi), null, 'total') +
    row(F.itemized ? 'Itemized deductions' : 'Standard deduction', '−' + usd(F.deduction),
      F.itemized ? `State and local taxes ${usd(F.saltPaid)} paid, ${usd(F.saltAllowed)} allowed after the cap` : null) +
    row('Taxable income', usd(F.taxable), null, 'total') + '</table>' +
    '<table class="ledger"><caption>Tax by bracket</caption>' + bracketRows +
    row('Additional Medicare tax', usd(F.addlMedicareOwed), '0.9% of wages over the threshold') +
    row('Total federal tax', usd(F.totalTax), null, 'total') + '</table>' +
    '<table class="ledger"><caption>Paid</caption>' +
    row('Withheld to date', usd(num(v.ytdFedWithheld))) +
    (num(v.paychecksLeft) ? row('Withholding on remaining paychecks', usd(num(v.paychecksLeft) * num(v.fedPerCheck))) : '') +
    (num(v.futureVests) ? row('Withholding on remaining vests', usd(F.futureVestWithholding), '22% (37% over $1M of supplemental wages)') : '') +
    (r.status === 'mfj' && num(v.spouseFedWithheld) ? row('Spouse withholding', usd(num(v.spouseFedWithheld))) : '') +
    (F.addlMedicareWithheld ? row('Additional Medicare withheld', usd(F.addlMedicareWithheld)) : '') +
    (F.estPaid ? row('Estimated payments', usd(F.estPaid)) : '') +
    row(F.balance >= 0 ? 'Balance due' : 'Refund', usd(Math.abs(F.balance)), null, 'total') + '</table>' +
    `<p class="r-note">Top federal rate ${pct(F.marginal)}. Each $10,000 of RSUs withheld at 22% leaves ${usd(10000 * F.rsuGapRate)} unpaid at this rate.` +
    (F.safeHarborTarget ? ` Safe-harbor target: ${usd(F.safeHarborTarget)} paid by year-end.` : ' Add last year\'s tax in the calculator to check the safe-harbor rule.') + '</p></section>';

  // ---------- 3. State ----------
  if (hasState) {
    html += `<section class="r-section"><h2>3. ${esc(sn)}</h2><table class="ledger">` +
      row('Taxable income', usd(S.taxable)) + row('Tax', usd(S.tax)) +
      row('Withheld and paid', '−' + usd(S.withheld + num(v.stateEstPaid))) +
      row(S.balance >= 0 ? 'Balance due' : 'Refund', usd(Math.abs(S.balance)), null, 'total') + '</table>' +
      `<p class="r-note">Top ${esc(sn)} rate ${pct(S.marginal)} vs ${pct(TrueUp.STATES[v.state].supplementalRate)} withheld on RSUs.` +
      (v.state === 'CA' ? ' California 2026 brackets above the first are estimated until the FTB publishes them.' : '') + '</p></section>';
  }

  // ---------- 4. 2027 withholding ----------
  const vests2026 = num(v.ytdSupplemental) + num(v.futureVests);
  const w = W4Plan.plan({
    status: v.status, state: v.state, wagePerCheck: num(v.wagePerCheck), checksPerYear: 26,
    fedPerCheck: num(v.fedPerCheck), statePerCheck: num(v.statePerCheck), rsuVests: vests2026,
    spouseWages: v.spouseWages, spouseFedWithheld: v.spouseFedWithheld, spouseStateWithheld: v.spouseStateWithheld,
    otherIncome: v.otherIncome, propertyTax: v.propertyTax, otherItemized: v.otherItemized,
    priorYearTax: F.totalTax, priorYearAgiOver150k: r.agi > 150000,
  });
  html += '<section class="r-section"><h2>4. 2027 withholding</h2>' +
    `<p>Assuming 2027 looks like 2026 (same paycheck, about ${usd(vests2026)} in RSUs and bonus, 26 paychecks):</p><table class="ledger">` +
    row('W-4 line 4(c), extra per paycheck', usd(w.fed.extraPerCheck), 'Covers the full projected balance') +
    row('Minimum to avoid a penalty', usd(w.fed.extraPerCheckSafeHarbor) + ' per paycheck', `Withhold at least ${w.fed.safeHarborTarget ? usd(w.fed.safeHarborTarget) : '90% of 2027 tax'} in total`) +
    (w.rsuElection ? row('Or elect this RSU withholding rate', w.rsuElection.covers ? pct(w.rsuElection.rateToElect) : '37% + line 4(c)', 'If your plan allows it') : '') +
    (w.state && w.state.extraPerCheck >= 5 ? row(`${esc(sn)} extra per paycheck`, usd(w.state.extraPerCheck), `Form ${w.state.form}`) : '') +
    '</table><p class="r-note">Rerun at usebackbone.one/w4 with your actual 2027 numbers once you know your raise and refresher grants.</p></section>';

  // ---------- 5. Cost basis ----------
  const lots = (filing && filing.lots) || [];
  const results = lots.map((l) => {
    const x = {};
    for (const k of Object.keys(l)) x[k] = /Date$/.test(k) || k === 'type' ? l[k] : num(l[k]);
    if (l.type === 'ESPP') x.discount = x.discount / 100;
    try { return l.type === 'RSU' ? Basis.rsu(x) : Basis.espp(x); } catch (e) { return null; }
  }).filter((x) => x && x.shares > 0 && x.proceeds > 0);
  if (results.length) {
    const s = Basis.summarize(results, F.marginal);
    html += '<section class="r-section"><h2>5. Cost-basis corrections (Form 8949)</h2>' +
      `<p>${s.lotsNeedingFix} of ${results.length} sale${results.length === 1 ? '' : 's'} need a correction. Without it you'd report ${usd(s.overstatedGain)} of gain that isn't real, roughly ${usd(s.taxSaved)} of extra federal tax.</p>` +
      '<div class="r-scroll"><table class="r-table"><thead><tr><th>Sale</th><th>Part</th><th>(d) Proceeds</th><th>(e) Basis reported</th><th>(f) Code</th><th>(g) Adjustment</th><th>(h) Gain</th></tr></thead><tbody>' +
      results.map((x) => `<tr><td>${x.shares} ${x.type} sh, sold ${esc(x.sold)}</td><td>${x.part || '—'}</td><td>${usd2(x.proceeds)}</td><td>${usd2(x.reportedBasis)}</td><td>${x.needsFix ? 'B' : ''}</td><td>${x.needsFix ? usd2(x.adjustment) : ''}</td><td>${usd2(x.gain)}</td></tr>`).join('') +
      '</tbody></table></div><p class="r-note">Column (g) is the reported basis minus the correct basis: negative when the broker\'s basis is too low. Most tax software fills this in when you enter the corrected basis.</p></section>';
  }

  // ---------- 6. For your CPA ----------
  html += `<section class="r-section"><h2>${results.length ? 6 : 5}. Notes for your tax preparer</h2><ul>` +
    '<li>RSU income is included in W-2 box 1; vest-date value is the cost basis of shares received.</li>' +
    '<li>Federal tax uses 2026 brackets (Rev. Proc. 2025-32), the $40,400 SALT cap with its phase-down, and the 0.9% Additional Medicare Tax.</li>' +
    '<li>Not modeled: AMT, long-term capital gain rates, net investment income tax, credits, the itemized-deduction limit in the 37% bracket' + (v.state === 'NY' || v.state === 'NYC' ? ', NY tax benefit recapture' : '') + '.</li>' +
    '<li>Inputs are as entered by the taxpayer from pay stubs and are not verified.</li></ul>' +
    '<p class="r-note">Backbone provides planning estimates, not tax advice. usebackbone.one</p></section>';

  $('report').innerHTML = html;
  $('printReport').addEventListener('click', () => window.print());
})();
