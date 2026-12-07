// Rendering for the small calculators (Social Security, ESPP, moved states). Math lives in tools.js.
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const form = $('tool');
  const tool = form.dataset.tool;
  const STORAGE_KEY = 'backbone.tool.' + tool + '.v1';

  const parseMoney = (v) => {
    const x = parseFloat(String(v).replace(/[^0-9.]/g, ''));
    return Number.isFinite(x) ? x : 0;
  };
  const usd = (x) => '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const usd2 = (x) => '$' + Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const pct = (x) => Math.round(x * 100) + '%';
  const fmtDate = (s) => new Date(s + 'T12:00:00Z').toLocaleDateString('en-US', { month: 'long', day: 'numeric', year: 'numeric', timeZone: 'UTC' });

  if (tool === 'moved') {
    let rows = '';
    for (let k = 1; k <= 6; k++) {
      rows += `<div class="field"><label for="vd${k}">Vest ${k} date</label><input class="input" type="date" id="vd${k}"></div>` +
        `<div class="field"><label for="vv${k}">Vest ${k} value</label><div class="money"><input class="input" id="vv${k}" inputmode="decimal" placeholder="${k === 1 ? '40,000' : ''}"></div></div>`;
    }
    $('vestRows').innerHTML = rows;
  }

  const inputs = () => Array.from(form.querySelectorAll('input, select'));

  function save() {
    const v = {};
    for (const el of inputs()) v[el.id] = el.type === 'checkbox' ? el.checked : el.value;
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(v)); } catch (e) { /* storage unavailable */ }
  }
  function restore() {
    let v = null;
    try { v = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); } catch (e) { /* storage unavailable */ }
    if (!v) return;
    for (const el of inputs()) {
      if (v[el.id] === undefined) continue;
      if (el.type === 'checkbox') el.checked = !!v[el.id]; else el.value = v[el.id];
    }
  }

  function empty(label, text) {
    return `<p class="result-label">${label}</p><p class="result-empty">${text}</p>`;
  }

  function renderSS() {
    const vals = ['ss1', 'ss2', 'ss3'].map((id) => parseMoney($(id).value)).filter((x) => x > 0);
    if (vals.length < 2) return empty('Coming back to you', 'Enter what at least two employers withheld.');
    const r = Tools.excessSocialSecurity(vals);
    let html = '<p class="result-label">Coming back to you</p>';
    if (r.refundable < 1) {
      html += '<p class="result-figure">$0</p><p class="result-sub">Your combined withholding is under the 2026 maximum.</p>';
    } else {
      html += `<p class="result-figure">${usd(r.refundable)}</p><p class="result-sub">credit on your 2026 return (Schedule 3, line 11)</p>`;
    }
    html += '<div class="split">' +
      `<div><p class="k">Withheld in total</p><p class="v">${usd2(r.total)}</p></div>` +
      `<div><p class="k">2026 maximum</p><p class="v">${usd2(r.max)}</p></div></div>`;
    if (r.singleEmployerOver) {
      html += '<div class="callout warn"><strong>One employer withheld more than the maximum by itself</strong>' +
        '<p>That part is a payroll error. Ask that employer for a refund of the amount over ' + usd2(r.max) + '; the IRS only refunds the overlap between employers.</p></div>';
    }
    return html;
  }

  function renderESPP() {
    const g = (id) => parseMoney($(id).value);
    if (!$('offerDate').value || !$('purchaseDate').value || !g('pricePaid') || !g('purchaseFmv') || !g('priceNow') || !g('shares')) {
      return empty('Sell now or hold', 'Enter your purchase details and today\'s price.');
    }
    const fed = +$('fedRate').value, st = +$('stateRate').value, niit = $('niit').checked ? 0.038 : 0;
    const ltFed = fed >= 0.37 ? 0.20 : 0.15;
    const r = Tools.esppCompare({
      offerDate: $('offerDate').value, purchaseDate: $('purchaseDate').value,
      offerFmv: g('offerFmv') || g('purchaseFmv'), purchaseFmv: g('purchaseFmv'), pricePaid: g('pricePaid'),
      shares: g('shares'), priceNow: g('priceNow'), priceLater: $('priceLater').value.trim() ? g('priceLater') : undefined,
      discount: +$('discount').value,
      ordinaryRate: fed + st, // ordinary ESPP income is wages: no NIIT
      ltcgRate: ltFed + st + niit,
    });
    if (r.alreadyQualifying) {
      return '<p class="result-label">Sell now or hold</p><p class="result-figure">Already qualifying</p>' +
        '<p class="result-sub">These shares already get the qualifying treatment. Holding longer changes nothing for tax; it\'s purely an investment decision.</p>';
    }
    const saved = r.taxSavedByHolding;
    let html = '<p class="result-label">Holding until ' + fmtDate(r.qualifyingDate) + ' saves</p>';
    html += `<p class="result-figure">${usd(Math.max(0, saved))}</p><p class="result-sub">in tax at today's price, ${r.daysToQualify} days from now</p>`;
    html += '<div class="split">' +
      `<div><p class="k">Sell today, after tax</p><p class="v">${usd(r.sellNow.net)}</p></div>` +
      `<div><p class="k">Hold${$('priceLater').value.trim() ? ', at your price' : ', same price'}</p><p class="v">${usd(r.hold.net)}</p></div></div>`;
    const drop = r.breakEvenDrop;
    html += '<div class="callout ' + (drop < 0.1 ? 'warn' : 'alt') + '"><strong>Break-even: ' + usd2(r.breakEvenPrice) + ' per share</strong>' +
      `<p>If the stock is below that on ${fmtDate(r.qualifyingDate)}, a drop of ${pct(Math.max(0, drop))} from today, selling now would have left you with more. ` +
      (drop < 0.1 ? 'Single stocks often move that much in a year, so the tax savings are a thin cushion.' : 'That\'s a reasonable cushion, but it\'s still one stock you\'re holding on purpose.') + '</p></div>';
    html += '<details class="math"><summary>The math</summary><table class="ledger"><caption>Sell today (disqualifying)</caption>' +
      `<tr><td>Ordinary income<span class="note">Spread at purchase, taxed at ${pct(fed + st)}</span></td><td>${usd(r.sellNow.ordinary)}</td></tr>` +
      `<tr><td>${r.longTermNow ? 'Long-term' : 'Short-term'} capital ${r.sellNow.gain >= 0 ? 'gain' : 'loss'}</td><td>${usd(r.sellNow.gain)}</td></tr>` +
      `<tr class="total"><td>Tax</td><td>${usd(r.sellNow.tax)}</td></tr></table>` +
      '<table class="ledger"><caption>Hold (qualifying)</caption>' +
      `<tr><td>Ordinary income<span class="note">Lesser of gain or discount at offering price</span></td><td>${usd(r.hold.ordinary)}</td></tr>` +
      `<tr><td>Long-term capital ${r.hold.gain >= 0 ? 'gain' : 'loss'}<span class="note">Taxed at ${pct(ltFed + st + niit)}</span></td><td>${usd(r.hold.gain)}</td></tr>` +
      `<tr class="total"><td>Tax</td><td>${usd(r.hold.tax)}</td></tr></table></details>`;
    return html;
  }

  function renderMoved() {
    const vests = [];
    for (let k = 1; k <= 6; k++) if ($('vd' + k).value && parseMoney($('vv' + k).value)) vests.push({ date: $('vd' + k).value, value: parseMoney($('vv' + k).value) });
    if (!$('grantDate').value || !$('moveDate').value || !vests.length) return empty('Taxable by your old state', 'Enter the grant date, move date and a vest.');
    const r = Tools.rsuSourcing({ grantDate: $('grantDate').value, moveDate: $('moveDate').value, vests });
    const oldS = $('oldState').value, newS = $('newState').value;
    let html = `<p class="result-label">Taxable by ${oldS}</p><p class="result-figure">${usd(r.oldState)}</p>` +
      `<p class="result-sub">of ${usd(r.total)} in vests (${pct(r.total ? r.oldState / r.total : 0)})</p>`;
    html += '<table class="ledger"><caption>By vest</caption>' +
      r.rows.map((x) => `<tr><td>${fmtDate(x.date)}<span class="note">${pct(x.share)} of workdays in ${oldS}</span></td><td>${usd(x.oldState)}</td></tr>`).join('') +
      '</table>';
    const noTax = ['Washington', 'Texas', 'Florida', 'Nevada'].includes(newS);
    html += '<div class="callout alt"><strong>' + (noTax ? `${newS} won't tax the rest` : `${newS} taxes the rest, and usually credits what ${oldS} takes`) + '</strong>' +
      `<p>Check that your W-2 shows about ${usd(r.oldState)} of these vests as ${oldS} wages. If it shows all of it, ask payroll for a corrected W-2 before you file.</p></div>`;
    return html;
  }

  function render() {
    save();
    $('out').innerHTML = tool === 'ss' ? renderSS() : tool === 'espp' ? renderESPP() : renderMoved();
  }

  restore();
  form.addEventListener('input', render);
  form.querySelectorAll('.money .input').forEach((el) => el.addEventListener('blur', () => {
    if (el.value.trim() === '') return;
    const n = parseMoney(el.value);
    el.value = n.toLocaleString('en-US', { maximumFractionDigits: 2 });
  }));
  render();
})();
