// Small calculators: excess Social Security, ESPP sell-or-hold, RSU income sourcing after a move.
// Pure functions, no DOM. Works in browser and Node.
(function (root) {
  'use strict';

  // ---------- Excess Social Security (two or more employers) ----------
  // 2026 wage base $184,500 (SSA). Each spouse is counted separately.
  const SS = { 2026: { wageBase: 184500, rate: 0.062 } };

  function excessSocialSecurity(withheldByEmployer, year = 2026) {
    const p = SS[year] || SS[2026];
    const max = p.wageBase * p.rate;
    const list = (withheldByEmployer || []).map((x) => Math.max(0, +x || 0));
    const total = list.reduce((a, b) => a + b, 0);
    // One employer withholding more than the max is that employer's mistake: IRS won't refund it.
    const singleEmployerOver = list.some((x) => x > max + 0.5);
    const refundable = list.length > 1 ? Math.max(0, list.reduce((a, b) => a + Math.min(b, max), 0) - max) : 0;
    return { max, total, refundable, singleEmployerOver, employers: list.length };
  }

  // ---------- ESPP: sell now vs hold for qualifying ----------
  const DAY = 86400000;
  const toDate = (s) => (s instanceof Date ? s : new Date(String(s) + 'T12:00:00Z'));
  const addYears = (d, n) => { const x = new Date(d); x.setUTCFullYear(x.getUTCFullYear() + n); return x; };

  /**
   * i: offerDate, purchaseDate, sellDate (today), offerFmv, purchaseFmv, pricePaid, shares,
   *    priceNow, priceLater (expected price on the qualifying date; default priceNow),
   *    discount (plan discount, default 0.15), ordinaryRate, ltcgRate (both combined fed+state+NIIT)
   */
  function esppCompare(i) {
    const n = (v, d = 0) => (Number.isFinite(+v) && v !== '' && v !== null ? +v : d);
    const sh = n(i.shares), paid = n(i.pricePaid), pFmv = n(i.purchaseFmv), oFmv = n(i.offerFmv);
    const now = n(i.priceNow), later = n(i.priceLater, now);
    const disc = n(i.discount, 0.15), ord = n(i.ordinaryRate), lt = n(i.ltcgRate);
    const offerDate = toDate(i.offerDate), purchaseDate = toDate(i.purchaseDate), today = toDate(i.sellDate || new Date().toISOString().slice(0, 10));
    const qualifyingDate = new Date(Math.max(addYears(offerDate, 2).getTime() + DAY, addYears(purchaseDate, 1).getTime() + DAY));
    const longTermNow = today.getTime() > addYears(purchaseDate, 1).getTime();
    const alreadyQualifying = today.getTime() >= qualifyingDate.getTime();

    function disqualifying(price) {
      const ordinary = Math.max(0, pFmv - paid) * sh; // taxed as wages even if price fell
      const gain = (price - pFmv) * sh;               // capital gain or loss
      const gainRate = longTermNow ? lt : ord;
      const tax = ordinary * ord + gain * gainRate;   // losses offset at the same rate (simplified)
      return { ordinary, gain, tax, proceeds: price * sh, net: price * sh - tax };
    }
    function qualifying(price) {
      const totalGain = (price - paid) * sh;
      const ordinary = totalGain > 0 ? Math.min(totalGain, oFmv * disc * sh) : 0;
      const gain = totalGain - ordinary;
      const tax = ordinary * ord + gain * lt;
      return { ordinary, gain, tax, proceeds: price * sh, net: price * sh - tax };
    }

    const sellNow = alreadyQualifying ? qualifying(now) : disqualifying(now);
    const hold = qualifying(later);
    // Price on the qualifying date at which holding nets the same as selling today.
    let lo = 0, hi = Math.max(now, paid, 1) * 3;
    for (let k = 0; k < 80; k++) {
      const mid = (lo + hi) / 2;
      if (qualifying(mid).net < sellNow.net) lo = mid; else hi = mid;
    }
    const breakEven = (lo + hi) / 2;
    return {
      qualifyingDate: qualifyingDate.toISOString().slice(0, 10),
      daysToQualify: Math.max(0, Math.ceil((qualifyingDate - today) / DAY)),
      alreadyQualifying, longTermNow,
      sellNow, hold,
      taxSavedByHolding: sellNow.tax - qualifying(now).tax,
      breakEvenPrice: breakEven,
      breakEvenDrop: now > 0 ? 1 - breakEven / now : 0,
    };
  }

  // ---------- RSU sourcing after a move ----------
  // CA and NY source RSU income by workdays in the state between grant and vest.
  // Weekdays are used as a proxy for workdays.
  function weekdays(a, b) {
    let start = toDate(a), end = toDate(b);
    if (end <= start) return 0;
    let days = Math.round((end - start) / DAY), count = Math.floor(days / 7) * 5;
    let d = new Date(start.getTime() + Math.floor(days / 7) * 7 * DAY);
    while (d < end) { const w = d.getUTCDay(); if (w !== 0 && w !== 6) count++; d = new Date(d.getTime() + DAY); }
    return count;
  }

  /** i: grantDate, moveDate, vests: [{ date, value }] */
  function rsuSourcing(i) {
    const rows = (i.vests || []).filter((v) => v && v.date && +v.value > 0).map((v) => {
      const total = weekdays(i.grantDate, v.date);
      const before = weekdays(i.grantDate, toDate(i.moveDate) < toDate(v.date) ? i.moveDate : v.date);
      const share = total > 0 ? before / total : 0;
      return { date: v.date, value: +v.value, share, oldState: +v.value * share, newState: +v.value * (1 - share) };
    });
    const sum = (k) => rows.reduce((a, r) => a + r[k], 0);
    return { rows, total: sum('value'), oldState: sum('oldState'), newState: sum('newState') };
  }

  const api = { SS, excessSocialSecurity, esppCompare, rsuSourcing, weekdays };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Tools = api;
})(typeof self !== 'undefined' ? self : this);
