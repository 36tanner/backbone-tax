// Cost-basis correction for RSU and ESPP share sales (Form 8949).
// Pure functions, no DOM. Works in browser (window.Basis) and Node.
//
// Why this exists: brokers often report RSU basis as $0 (or leave it blank) and report ESPP
// basis as the discounted purchase price. The income was already taxed on your W-2, so filing
// the 1099-B as-is taxes it twice.
(function (root) {
  'use strict';


  function parseDate(s) {
    if (!s) return null;
    const d = new Date(s + 'T00:00:00Z');
    return Number.isNaN(d.getTime()) ? null : d;
  }

  // Long-term means held MORE than one year: sold after the one-year anniversary date.
  function isLongTerm(acquired, sold) {
    const a = parseDate(acquired), s = parseDate(sold);
    if (!a || !s) return null;
    const anniversary = new Date(Date.UTC(a.getUTCFullYear() + 1, a.getUTCMonth(), a.getUTCDate()));
    return s.getTime() > anniversary.getTime();
  }

  function addYears(dateStr, years) {
    const d = parseDate(dateStr);
    return d ? new Date(Date.UTC(d.getUTCFullYear() + years, d.getUTCMonth(), d.getUTCDate())) : null;
  }

  // ESPP qualifying disposition: sold more than 2 years after the offering (grant) date
  // AND more than 1 year after the purchase date (IRC §423(a)(1)).
  function isQualifying(offeringDate, purchaseDate, saleDate) {
    const s = parseDate(saleDate);
    const two = addYears(offeringDate, 2), one = addYears(purchaseDate, 1);
    if (!s || !two || !one) return null;
    return s.getTime() > two.getTime() && s.getTime() > one.getTime();
  }

  /**
   * RSU sale.
   * lot: { shares, proceeds, vestDate, saleDate, vestPrice (FMV per share at vest), reportedBasis }
   */
  function rsu(lot) {
    const shares = +lot.shares || 0;
    const correctBasis = shares * (+lot.vestPrice || 0);
    const proceeds = +lot.proceeds || 0;
    return finish({
      type: 'RSU',
      shares, proceeds, correctBasis,
      reportedBasis: +lot.reportedBasis || 0,
      acquired: lot.vestDate, sold: lot.saleDate,
      longTerm: isLongTerm(lot.vestDate, lot.saleDate),
      ordinaryIncome: 0, // already on your W-2 when the shares vested
      notes: ['The value at vest was taxed as wages on your W-2, so it becomes your cost basis.'],
    });
  }

  /**
   * ESPP sale (§423 plan).
   * lot: { shares, proceeds, offeringDate, purchaseDate, saleDate,
   *        offeringPrice (FMV per share on offering date), purchaseFmv (FMV per share on purchase date),
   *        purchasePrice (what you paid per share), discount (e.g. 0.15), reportedBasis }
   */
  function espp(lot) {
    const shares = +lot.shares || 0;
    const proceeds = +lot.proceeds || 0;
    const paid = shares * (+lot.purchasePrice || 0);
    const qualifying = isQualifying(lot.offeringDate, lot.purchaseDate, lot.saleDate);
    let ordinaryIncome;
    const notes = [];

    if (qualifying) {
      // Ordinary income is the lesser of (a) actual gain over what you paid and
      // (b) the discount measured at the offering date. Never negative.
      const actualGain = proceeds - paid;
      const offeringDiscount = shares * (+lot.offeringPrice || 0) * (+lot.discount || 0);
      ordinaryIncome = Math.max(0, Math.min(actualGain, offeringDiscount));
      notes.push('Qualifying sale: part of your gain is ordinary income (the smaller of your actual gain or the discount at the offering date); the rest is a long-term capital gain.');
      notes.push('Some employers do not put this amount on your W-2. If yours didn\'t, report it as wages on Form 1040, line 1.');
    } else {
      // Disqualifying: the bargain element at purchase is ordinary income, even if you sold at a loss.
      ordinaryIncome = Math.max(0, shares * ((+lot.purchaseFmv || 0) - (+lot.purchasePrice || 0)));
      notes.push('Disqualifying sale: the discount at purchase (value on purchase date minus what you paid) is ordinary income, usually already included on your W-2.');
    }

    return finish({
      type: 'ESPP',
      shares, proceeds,
      correctBasis: paid + ordinaryIncome,
      reportedBasis: +lot.reportedBasis || 0,
      acquired: lot.purchaseDate, sold: lot.saleDate,
      longTerm: qualifying ? true : isLongTerm(lot.purchaseDate, lot.saleDate),
      qualifying,
      ordinaryIncome,
      notes,
    });
  }

  function finish(r) {
    const round2 = (x) => Math.round(x * 100) / 100;
    r.correctBasis = round2(r.correctBasis);
    r.ordinaryIncome = round2(r.ordinaryIncome);
    r.gain = round2(r.proceeds - r.correctBasis);
    r.reportedGain = round2(r.proceeds - r.reportedBasis);
    // Form 8949: keep the broker's basis in column (e), code B in (f), and the correction in (g).
    // A basis that's too low means a negative adjustment.
    r.adjustment = round2(r.reportedBasis - r.correctBasis);
    r.needsFix = Math.abs(r.adjustment) >= 1;
    r.overstatedGain = round2(r.reportedGain - r.gain);
    r.part = r.longTerm === null ? null : (r.longTerm ? 'II' : 'I'); // Form 8949 Part I = short term
    return r;
  }

  function summarize(results, marginalRate) {
    const overstated = results.reduce((s, r) => s + (r.needsFix ? r.overstatedGain : 0), 0);
    return {
      overstatedGain: Math.round(overstated * 100) / 100,
      // Rough tax saved by fixing: overstated gain × the rate it would have been taxed at.
      taxSaved: Math.max(0, Math.round(overstated * (marginalRate || 0))),
      lotsNeedingFix: results.filter((r) => r.needsFix).length,
    };
  }

  const api = { rsu, espp, summarize, isLongTerm, isQualifying };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Basis = api;
})(typeof self !== 'undefined' ? self : this);
