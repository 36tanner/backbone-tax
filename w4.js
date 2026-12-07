// 2027 withholding planner. Pure functions on top of tax.js (TrueUp). Works in browser and Node.
(function (root) {
  'use strict';
  const TrueUp = root.TrueUp || (typeof require !== 'undefined' ? require('./tax.js') : null);

  const YEAR = 2027;
  // Federal estimated-tax due dates for tax year 2027. Jan 15, 2028 is a Saturday and Jan 17 is
  // MLK Day, so the fourth payment is due Tuesday, Jan 18.
  const FED_QUARTERS = [
    { due: 'April 15, 2027', share: 0.25 },
    { due: 'June 15, 2027', share: 0.25 },
    { due: 'September 15, 2027', share: 0.25 },
    { due: 'January 18, 2028', share: 0.25 },
  ];
  // California front-loads its estimates: 30% / 40% / 0% / 30%.
  const CA_QUARTERS = [
    { due: 'April 15, 2027', share: 0.30 },
    { due: 'June 15, 2027', share: 0.40 },
    { due: 'September 15, 2027', share: 0 },
    { due: 'January 18, 2028', share: 0.30 },
  ];
  const MAX_ELECTABLE_RSU_RATE = 0.37;

  /**
   * inputs:
   *  status, state                      as in TrueUp.compute
   *  wagePerCheck, checksPerYear        regular taxable wages per paycheck and paychecks in 2027
   *  fedPerCheck, statePerCheck         current withholding per paycheck
   *  checksLeft                         paychecks left once a new W-4 takes effect (default: all of them)
   *  rsuVests, bonus                    expected 2027 RSU vest value and cash bonus
   *  spouseWages, spouseFedWithheld, spouseStateWithheld   2027 full-year (mfj)
   *  otherIncome, propertyTax, otherItemized
   *  priorYearTax                       2026 total federal tax (Form 1040 line 24)
   *  priorYearAgiOver150k
   */
  function plan(i) {
    const n = (v) => (Number.isFinite(+v) ? +v : 0);
    const checks = Math.max(1, Math.round(n(i.checksPerYear)) || 26);
    const checksLeft = Math.min(checks, Math.max(1, Math.round(n(i.checksLeft)) || checks));
    const rsu = n(i.rsuVests);
    const bonus = n(i.bonus);

    const r = TrueUp.compute({
      year: YEAR,
      status: i.status,
      state: i.state,
      ytdWages: 0, ytdFedWithheld: 0, ytdStateWithheld: 0, ytdSupplemental: 0,
      paychecksLeft: checks,
      wagePerCheck: n(i.wagePerCheck),
      fedPerCheck: n(i.fedPerCheck),
      statePerCheck: n(i.statePerCheck),
      futureVests: rsu + bonus,
      spouseWages: i.spouseWages, spouseFedWithheld: i.spouseFedWithheld, spouseStateWithheld: i.spouseStateWithheld,
      otherIncome: i.otherIncome,
      propertyTax: i.propertyTax,
      otherItemized: i.otherItemized,
      priorYearTax: i.priorYearTax,
      priorYearAgiOver150k: i.priorYearAgiOver150k,
    });
    const F = r.federal, S = r.state;
    const hasState = i.state && i.state !== 'none';

    // Federal: the amount withholding falls short, two ways to size the fix.
    const shortfall = Math.max(0, F.balance);
    const safeGap = F.safeHarborGap; // already 0 when withholding meets 90% / 100% / 110%
    const fed = {
      balance: F.balance,
      totalTax: F.totalTax,
      withheld: F.withheld,
      marginal: F.marginal,
      safeHarborTarget: F.safeHarborTarget,
      usesPriorYear: F.safeHarborTarget !== null && n(i.priorYearTax) > 0 &&
        F.safeHarborTarget < 0.9 * F.totalTax - 0.5,
      extraPerCheck: shortfall / checksLeft,
      extraPerCheckSafeHarbor: safeGap / checksLeft,
      refundPerCheck: F.balance < 0 ? -F.balance / checks : 0,
      quarters: FED_QUARTERS.map((q) => ({ due: q.due, amount: shortfall * q.share })),
      safeHarborQuarters: FED_QUARTERS.map((q) => ({ due: q.due, amount: safeGap * q.share })),
    };

    // Raising the RSU withholding rate instead of paycheck withholding.
    let rsuElection = null;
    // An elected rate only changes vests under the $1M supplemental line; above it 37% is mandatory.
    const electable = Math.min(rsu, Math.max(0, 1000000 - bonus));
    if (electable > 0 && shortfall > 0) {
      const needed = TrueUp.FED.supplementalRate + shortfall / electable;
      rsuElection = {
        rateNeeded: needed,
        covers: needed <= MAX_ELECTABLE_RSU_RATE,
        rateToElect: Math.min(MAX_ELECTABLE_RSU_RATE, Math.ceil(needed * 100) / 100),
        coveredAt37: Math.min(shortfall, electable * (MAX_ELECTABLE_RSU_RATE - TrueUp.FED.supplementalRate)),
      };
    }

    let state = null;
    if (hasState) {
      const stShort = Math.max(0, S.balance);
      const sched = i.state === 'CA' ? CA_QUARTERS : FED_QUARTERS;
      state = {
        code: i.state,
        balance: S.balance,
        tax: S.tax,
        withheld: S.withheld,
        extraPerCheck: stShort / checksLeft,
        form: { CA: 'DE 4', NY: 'IT-2104', NYC: 'IT-2104', NJ: 'NJ-W4', MA: 'M-4', IL: 'IL-W-4' }[i.state],
        quarters: sched.map((q) => ({ due: q.due, amount: stShort * q.share })),
      };
    }

    return { year: YEAR, checks, checksLeft, result: r, fed, rsuElection, state };
  }

  const api = { YEAR, FED_QUARTERS, CA_QUARTERS, MAX_ELECTABLE_RSU_RATE, plan };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.W4Plan = api;
})(typeof self !== 'undefined' ? self : this);
