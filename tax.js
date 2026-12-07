// Year-end true-up engine. Pure functions, no DOM. Works in browser and Node.
// Tax year 2026. Federal figures: IRS Rev. Proc. 2025-32. State tables marked VERIFY.
(function (root) {
  const YEAR = 2026;

  const FED = {
    std: { single: 16100, mfj: 32200 },
    brackets: {
      single: [[12400, 0.10], [50400, 0.12], [105700, 0.22], [201775, 0.24], [256225, 0.32], [640600, 0.35], [Infinity, 0.37]],
      mfj: [[24800, 0.10], [100800, 0.12], [211400, 0.22], [403550, 0.24], [512450, 0.32], [768700, 0.35], [Infinity, 0.37]],
    },
    supplementalRate: 0.22,
    supplementalHighRate: 0.37, // on supplemental wages over $1M in the year
    addlMedicareRate: 0.009,
    addlMedicareThreshold: { single: 200000, mfj: 250000 },
    addlMedicareWithholdingThreshold: 200000, // employer withholds over $200k regardless of status
    // 2026 SALT cap (OBBBA): $40,400, reduced by 30% of MAGI over $505,000, floor $10,000.
    saltCap: 40400, saltPhaseoutStart: 505000, saltPhaseoutRate: 0.30, saltFloor: 10000,
  };

  // 2027 (Rev. Proc. 2026-35). Confirmed from IRS coverage: standard deduction ($16,600 / $33,200) and the
  // 10% bracket tops ($12,800 / $25,600). Other thresholds are computed with the same inflation factor and
  // IRS rounding (down to $25 single, $50 joint). VERIFY against the Rev. Proc. table. SALT cap and
  // phase-down start rise 1% a year by statute.
  const FED_2027 = Object.assign({}, FED, {
    std: { single: 16600, mfj: 33200 },
    brackets: {
      single: [[12800, 0.10], [52025, 0.12], [109100, 0.22], [208275, 0.24], [264475, 0.32], [661250, 0.35], [Infinity, 0.37]],
      mfj: [[25600, 0.10], [104050, 0.12], [218200, 0.22], [416550, 0.24], [528950, 0.32], [793450, 0.35], [Infinity, 0.37]],
    },
    bracketsEstimated: true,
    saltCap: 40804, saltPhaseoutStart: 510050,
  });
  const FED_BY_YEAR = { 2026: FED, 2027: FED_2027 };
  const fedFor = (year) => FED_BY_YEAR[year] || FED;

  function saltCap(magi, year) {
    const F = fedFor(year);
    return Math.max(F.saltFloor, F.saltCap - Math.max(0, magi - F.saltPhaseoutStart) * F.saltPhaseoutRate);
  }

  // CA 2026: standard deduction ($5,900 / $11,800) and the 1% bracket top ($11,456) are published by FTB
  // (Tax News, Oct 2026). Remaining 2026 brackets are ESTIMATED by indexing 2025 tops by the same factor
  // (11456 / 11079). VERIFY against FTB's 2026 rate schedule when it posts in late December.
  const CA_INDEX = 11456 / 11079;
  const CA_2025_TOPS = [11079, 26264, 41452, 57542, 72724, 371479, 445771, 742953];
  const CA_RATES = [0.01, 0.02, 0.04, 0.06, 0.08, 0.093, 0.103, 0.113, 0.123];
  const CA = {
    std: { single: 5900, mfj: 11800 },
    bracketsEstimated: true,
    brackets: {
      single: CA_2025_TOPS.map((t, k) => [k === 0 ? 11456 : Math.round(t * CA_INDEX), CA_RATES[k]]).concat([[Infinity, 0.123]]),
    },
    sdiRate: 0.013, // 2026 SDI, no wage cap (EDD); deductible federally as state income tax
    mhsThreshold: 1000000, // 1% Mental Health Services tax on taxable income over $1M (all statuses)
    mhsRate: 0.01,
    exemptionCredit: { single: 153, mfj: 306 },
    exemptionPhaseoutAgi: { single: 252203, mfj: 504411 }, // simplified: credit drops to 0 above this
    supplementalRate: 0.1023,
  };
  CA.brackets.mfj = CA.brackets.single.map(([t, r]) => [t * 2, r]);

  // VERIFY: NY 2025 tables. High-income tax benefit recapture is NOT modeled yet.
  const NY = {
    std: { single: 8000, mfj: 16050 },
    brackets: {
      single: [[8500, 0.04], [11700, 0.045], [13900, 0.0525], [80650, 0.055], [215400, 0.06], [1077550, 0.0685], [5000000, 0.0965], [25000000, 0.103], [Infinity, 0.109]],
      mfj: [[17150, 0.04], [23600, 0.045], [27900, 0.0525], [161550, 0.055], [323200, 0.06], [2155350, 0.0685], [5000000, 0.0965], [25000000, 0.103], [Infinity, 0.109]],
    },
    supplementalRate: 0.117,
  };
  const NYC = {
    brackets: {
      single: [[12000, 0.03078], [25000, 0.03762], [50000, 0.03819], [Infinity, 0.03876]],
      mfj: [[21600, 0.03078], [45000, 0.03762], [90000, 0.03819], [Infinity, 0.03876]],
    },
    supplementalRate: 0.0425,
  };

  // VERIFY: NJ, MA, IL use 2025/2026 published rates; thresholds flagged where indexed.
  // NJ has no standard deduction: $1,000 exemption per person. No flat supplemental rate; employers
  // commonly withhold vests at the wage-table rate, approximated here at 6.37%.
  const NJ = {
    exemption: { single: 1000, mfj: 2000 },
    brackets: {
      single: [[20000, 0.014], [35000, 0.0175], [40000, 0.035], [75000, 0.05525], [500000, 0.0637], [1000000, 0.0897], [Infinity, 0.1075]],
      mfj: [[20000, 0.014], [50000, 0.0175], [70000, 0.0245], [80000, 0.035], [150000, 0.05525], [500000, 0.0637], [1000000, 0.0897], [Infinity, 0.1075]],
    },
    supplementalRate: 0.0637,
  };
  // MA: 5% flat after a $4,400 / $8,800 exemption, plus the 4% surtax on income over the indexed
  // threshold ($1,083,150 for 2025; 2026 ESTIMATED at +2.3%). Supplemental withholding 5%.
  const MA = {
    exemption: { single: 4400, mfj: 8800 },
    rate: 0.05,
    surtaxThreshold: 1108050, surtaxRate: 0.04, surtaxEstimated: true,
    supplementalRate: 0.05,
  };
  // IL: 4.95% flat after a $2,850 exemption per person, which disappears above $250k / $500k AGI.
  const IL = {
    exemption: { single: 2850, mfj: 5700 },
    exemptionAgiLimit: { single: 250000, mfj: 500000 },
    rate: 0.0495,
    supplementalRate: 0.0495,
  };

  const STATES = {
    none: { label: 'No state income tax (WA, TX, FL, NV, ...)', supplementalRate: 0 },
    CA: { label: 'California', supplementalRate: CA.supplementalRate },
    NY: { label: 'New York (outside NYC)', supplementalRate: NY.supplementalRate },
    NYC: { label: 'New York City', supplementalRate: NY.supplementalRate + NYC.supplementalRate },
    NJ: { label: 'New Jersey', supplementalRate: NJ.supplementalRate },
    MA: { label: 'Massachusetts', supplementalRate: MA.supplementalRate },
    IL: { label: 'Illinois', supplementalRate: IL.supplementalRate },
  };

  function bracketTax(income, brackets) {
    let tax = 0, prev = 0;
    for (const [top, rate] of brackets) {
      if (income <= prev) break;
      tax += (Math.min(income, top) - prev) * rate;
      prev = top;
    }
    return tax;
  }

  function marginalRate(income, brackets) {
    for (const [top, rate] of brackets) if (income <= top) return rate;
    return brackets[brackets.length - 1][1];
  }

  function stateTax(state, status, agi, stateItemized = 0) {
    if (state === 'CA') {
      const taxable = Math.max(0, agi - Math.max(CA.std[status], stateItemized));
      let tax = bracketTax(taxable, CA.brackets[status]);
      tax += Math.max(0, taxable - CA.mhsThreshold) * CA.mhsRate;
      if (agi <= CA.exemptionPhaseoutAgi[status]) tax -= CA.exemptionCredit[status];
      return { tax: Math.max(0, tax), taxable, marginal: marginalRate(taxable, CA.brackets[status]) + (taxable > CA.mhsThreshold ? CA.mhsRate : 0) };
    }
    if (state === 'NY' || state === 'NYC') {
      const taxable = Math.max(0, agi - Math.max(NY.std[status], stateItemized));
      let tax = bracketTax(taxable, NY.brackets[status]);
      let marginal = marginalRate(taxable, NY.brackets[status]);
      if (state === 'NYC') {
        tax += bracketTax(taxable, NYC.brackets[status]);
        marginal += marginalRate(taxable, NYC.brackets[status]);
      }
      return { tax, taxable, marginal };
    }
    if (state === 'NJ') {
      const taxable = Math.max(0, agi - NJ.exemption[status]);
      return { tax: bracketTax(taxable, NJ.brackets[status]), taxable, marginal: marginalRate(taxable, NJ.brackets[status]) };
    }
    if (state === 'MA') {
      const taxable = Math.max(0, agi - MA.exemption[status]);
      const over = taxable > MA.surtaxThreshold;
      const tax = taxable * MA.rate + Math.max(0, taxable - MA.surtaxThreshold) * MA.surtaxRate;
      return { tax, taxable, marginal: MA.rate + (over ? MA.surtaxRate : 0) };
    }
    if (state === 'IL') {
      const ex = agi > IL.exemptionAgiLimit[status] ? 0 : IL.exemption[status];
      const taxable = Math.max(0, agi - ex);
      return { tax: taxable * IL.rate, taxable, marginal: IL.rate };
    }
    return { tax: 0, taxable: 0, marginal: 0 };
  }

  // Federal withholding the employer will apply to remaining vests.
  function rsuFederalWithholding(vestValue, ytdSupplemental) {
    const room = Math.max(0, 1000000 - ytdSupplemental);
    const low = Math.min(vestValue, room);
    return low * FED.supplementalRate + (vestValue - low) * FED.supplementalHighRate;
  }

  /**
   * inputs (all annual dollars unless noted):
   *  status: 'single' | 'mfj'
   *  state: 'none' | 'CA' | 'NY' | 'NYC'
   *  ytdWages: federal taxable wages YTD from latest pay stub (includes vested RSUs)
   *  ytdFedWithheld, ytdStateWithheld: YTD income tax withheld (includes RSU withholding)
   *  paychecksLeft, wagePerCheck, fedPerCheck, statePerCheck: remaining regular paychecks this year
   *  futureVests: value of RSUs still vesting this year
   *  ytdSupplemental: supplemental wages paid YTD (RSU vests + bonuses), for the $1M rule
   *  spouseWages, spouseFedWithheld, spouseStateWithheld: full-year projections (mfj only)
   *  otherIncome: interest, dividends, short-term gains (taxed as ordinary in this version)
   *  estPaid: federal estimated payments already made this year
   *  stateEstPaid: state estimated payments already made
   *  priorYearTax: last year's total federal tax (Form 1040 line 24)
   *  priorYearAgiOver150k: boolean
   *  year: 2026 (default) or 2027. 2027 swaps federal tables; state tables stay at 2026 levels.
   */
  function compute(i) {
    const year = FED_BY_YEAR[i.year] ? +i.year : YEAR;
    const FED = fedFor(year);
    const status = i.status === 'mfj' ? 'mfj' : 'single';
    const n = (v) => (Number.isFinite(+v) ? +v : 0);

    const yourWages = n(i.ytdWages) + n(i.paychecksLeft) * n(i.wagePerCheck) + n(i.futureVests);
    const spouseWages = status === 'mfj' ? n(i.spouseWages) : 0;
    const wages = yourWages + spouseWages;
    const agi = wages + n(i.otherIncome);

    // Federal liability
    // State withholding/payments made during 2026 (deductible on Schedule A in the year paid)
    const stRate = (STATES[i.state] || STATES.none).supplementalRate;
    const stateWithheld = i.state === 'none' ? 0 :
      n(i.ytdStateWithheld) + n(i.paychecksLeft) * n(i.statePerCheck) + n(i.futureVests) * stRate +
      (status === 'mfj' ? n(i.spouseStateWithheld) : 0);
    const sdi = i.state === 'CA' ? wages * CA.sdiRate : 0;
    const saltPaid = stateWithheld + n(i.stateEstPaid) + sdi + n(i.propertyTax);
    const saltAllowed = Math.min(saltPaid, saltCap(agi, year));
    const itemized = saltAllowed + n(i.otherItemized);
    const useItemized = itemized > FED.std[status];
    const fedDeduction = useItemized ? itemized : FED.std[status];
    const fedTaxable = Math.max(0, agi - fedDeduction);
    const fedIncomeTax = bracketTax(fedTaxable, FED.brackets[status]);
    const addlMedicareOwed = Math.max(0, wages - FED.addlMedicareThreshold[status]) * FED.addlMedicareRate;
    const addlMedicareWithheld =
      Math.max(0, yourWages - FED.addlMedicareWithholdingThreshold) * FED.addlMedicareRate +
      Math.max(0, spouseWages - FED.addlMedicareWithholdingThreshold) * FED.addlMedicareRate;
    const fedTotalTax = fedIncomeTax + addlMedicareOwed;

    // Federal payments
    const futureVestFedWh = rsuFederalWithholding(n(i.futureVests), n(i.ytdSupplemental));
    const fedWithheld =
      n(i.ytdFedWithheld) + n(i.paychecksLeft) * n(i.fedPerCheck) + futureVestFedWh +
      (status === 'mfj' ? n(i.spouseFedWithheld) : 0) + addlMedicareWithheld;
    const fedPaid = fedWithheld + n(i.estPaid);
    const fedBalance = fedTotalTax - fedPaid;

    // Safe harbor (federal): pay the smaller of 90% of this year or 100%/110% of last year
    const priorPct = i.priorYearAgiOver150k ? 1.10 : 1.00;
    const priorYearTarget = n(i.priorYearTax) > 0 ? n(i.priorYearTax) * priorPct : Infinity;
    const safeHarborTarget = Math.min(0.9 * fedTotalTax, priorYearTarget);
    const safeHarborGap = Math.max(0, safeHarborTarget - fedPaid);
    const penaltyFree = fedBalance < 1000 || safeHarborGap === 0;

    // State
    const st = stateTax(i.state, status, agi, n(i.propertyTax) + n(i.otherItemized));
    const stateRate = stRate;
    const stateBalance = st.tax - stateWithheld - n(i.stateEstPaid);

    const fedMarginal = marginalRate(fedTaxable, FED.brackets[status]);

    return {
      year,
      status,
      wages, agi,
      federal: {
        taxable: fedTaxable,
        deduction: fedDeduction,
        itemized: useItemized,
        saltPaid, saltAllowed, sdi,
        incomeTax: fedIncomeTax,
        addlMedicareOwed, addlMedicareWithheld,
        totalTax: fedTotalTax,
        withheld: fedWithheld,
        futureVestWithholding: futureVestFedWh,
        estPaid: n(i.estPaid),
        balance: fedBalance,
        marginal: fedMarginal,
        rsuGapRate: Math.max(0, fedMarginal - FED.supplementalRate),
        safeHarborTarget: Number.isFinite(safeHarborTarget) ? safeHarborTarget : null,
        safeHarborGap,
        penaltyFree,
      },
      state: {
        code: i.state,
        tax: st.tax,
        taxable: st.taxable,
        withheld: stateWithheld,
        balance: stateBalance,
        marginal: st.marginal,
        rsuGapRate: Math.max(0, st.marginal - stateRate),
      },
    };
  }

  // Tax that RSU/bonus income adds beyond what's withheld on it at the supplemental rates, assuming
  // salary withholding is right. Exact bracket math (not marginal rate x vest).
  function rsuShortfall({ status, state, salary, rsu, year }) {
    const st = STATES[state] ? state : 'none';
    const base = compute({ year, status, state: st, ytdWages: salary });
    const r = compute({ year, status, state: st, ytdWages: salary + rsu, ytdSupplemental: rsu });
    const fed = (r.federal.totalTax - base.federal.totalTax) - rsuFederalWithholding(rsu, 0) -
      (r.federal.addlMedicareWithheld - base.federal.addlMedicareWithheld);
    const stateGap = st === 'none' ? 0 : (r.state.tax - base.state.tax) - rsu * STATES[st].supplementalRate;
    return { federal: Math.max(0, fed), state: Math.max(0, stateGap), total: Math.max(0, fed) + Math.max(0, stateGap),
      fedMarginal: r.federal.marginal, stateMarginal: r.state.marginal };
  }

  const api = { YEAR, rsuShortfall, FED, FED_2027, fedFor, saltCap, CA, NY, NYC, NJ, MA, IL, STATES, bracketTax, marginalRate, stateTax, rsuFederalWithholding, compute };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.TrueUp = api;
})(typeof self !== 'undefined' ? self : this);
