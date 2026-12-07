// Hand-checked cost-basis cases. Run: node test-basis.js
const B = require('./basis.js');
let fail = 0;
const eq = (name, got, want, tol = 0.01) => {
  const ok = typeof want === 'boolean' || want === null ? got === want : Math.abs(got - want) <= tol;
  if (!ok) fail++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}: got ${got}, want ${want}`);
};

// 1. RSU sell-to-cover, broker shows $0 basis
let r = B.rsu({ shares: 40, vestPrice: 150, proceeds: 5990, vestDate: '2026-03-15', saleDate: '2026-03-15', reportedBasis: 0 });
eq('RSU stc basis', r.correctBasis, 6000);
eq('RSU stc gain (fees)', r.gain, -10);
eq('RSU stc adjustment', r.adjustment, -6000);
eq('RSU stc short-term', r.longTerm, false);
eq('RSU stc overstated gain', r.overstatedGain, 6000);

// 2. RSU held 14 months
r = B.rsu({ shares: 100, vestPrice: 100, proceeds: 15000, vestDate: '2025-01-10', saleDate: '2026-03-10', reportedBasis: 10000 });
eq('RSU held gain', r.gain, 5000);
eq('RSU held long-term', r.longTerm, true);
eq('RSU correct basis already reported -> no fix', r.needsFix, false);

// 3. ESPP disqualifying (sold 6 months after purchase)
const base = { shares: 100, offeringDate: '2025-01-01', purchaseDate: '2025-06-30', offeringPrice: 40, purchaseFmv: 50, purchasePrice: 34, discount: 0.15, reportedBasis: 3400 };
r = B.espp({ ...base, saleDate: '2025-12-30', proceeds: 5500 });
eq('ESPP disq qualifying flag', r.qualifying, false);
eq('ESPP disq ordinary income', r.ordinaryIncome, 1600);
eq('ESPP disq basis', r.correctBasis, 5000);
eq('ESPP disq gain', r.gain, 500);
eq('ESPP disq adjustment', r.adjustment, -1600);
eq('ESPP disq short-term', r.longTerm, false);

// 4. ESPP qualifying with gain
const q = { ...base, offeringDate: '2023-01-01', purchaseDate: '2023-06-30' };
r = B.espp({ ...q, saleDate: '2025-02-01', proceeds: 6000 });
eq('ESPP qual flag', r.qualifying, true);
eq('ESPP qual ordinary = offering discount', r.ordinaryIncome, 600);
eq('ESPP qual basis', r.correctBasis, 4000);
eq('ESPP qual gain', r.gain, 2000);
eq('ESPP qual long-term', r.longTerm, true);

// 5. ESPP qualifying sold below purchase price: no ordinary income
r = B.espp({ ...q, saleDate: '2025-02-01', proceeds: 3000 });
eq('ESPP qual loss ordinary', r.ordinaryIncome, 0);
eq('ESPP qual loss', r.gain, -400);

// 6. ESPP disqualifying sold at a loss: ordinary income still applies
r = B.espp({ ...base, saleDate: '2025-09-30', proceeds: 4000 });
eq('ESPP disq loss ordinary', r.ordinaryIncome, 1600);
eq('ESPP disq loss', r.gain, -1000);

// 7. Holding-period boundary: exactly one year is still short-term
eq('one year exactly = short', B.isLongTerm('2025-03-15', '2026-03-15'), false);
eq('one year + 1 day = long', B.isLongTerm('2025-03-15', '2026-03-16'), true);

// 8. Qualifying boundary: exactly 2 years from offering is not enough
eq('2y exactly not qualifying', B.isQualifying('2023-01-01', '2023-06-30', '2025-01-01'), false);

console.log(fail ? `\n${fail} failing` : '\nall passing');
process.exit(fail ? 1 : 0);
