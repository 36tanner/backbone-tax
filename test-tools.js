// Calculators in tools.js. Run: node test-tools.js
const X = require('./tools.js');
let fail = 0;
function eq(name, got, want, tol = 0.5) {
  const ok = Math.abs(got - want) <= tol;
  if (!ok) fail++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}: got ${(+got).toFixed(2)}, want ${(+want).toFixed(2)}`);
}
// Excess Social Security
let s = X.excessSocialSecurity([9000, 6000]);
eq('SS max 2026', s.max, 11439);
eq('SS refund two jobs', s.refundable, 15000 - 11439);
eq('SS no refund one job', X.excessSocialSecurity([12000]).refundable, 0);
eq('SS single employer over flagged', +X.excessSocialSecurity([12000, 1000]).singleEmployerOver, 1, 0);
eq('SS over-withholder only counts to max', X.excessSocialSecurity([12000, 1000]).refundable, 1000);

// ESPP: offer FMV 100, purchase FMV 150, paid 85, 100 shares, price now 160, rates 40% / 20%
const base = { offerDate: '2025-06-01', purchaseDate: '2026-06-01', sellDate: '2026-12-07', offerFmv: 100, purchaseFmv: 150, pricePaid: 85, shares: 100, priceNow: 160, ordinaryRate: 0.40, ltcgRate: 0.20 };
let e = X.esppCompare(base);
eq('ESPP disq ordinary', e.sellNow.ordinary, 6500);
eq('ESPP disq short-term gain', e.sellNow.gain, 1000);
eq('ESPP disq tax', e.sellNow.tax, 6500 * 0.4 + 1000 * 0.4);
eq('ESPP qualifying ordinary = 15% of offer FMV', e.hold.ordinary, 1500);
eq('ESPP qualifying tax', e.hold.tax, 1500 * 0.4 + (7500 - 1500) * 0.2);
console.log(e.qualifyingDate === '2027-06-02' ? 'PASS  qualifying date' : (fail++, 'FAIL  qualifying date ' + e.qualifyingDate));
eq('ESPP break-even nets equal', X.esppCompare({ ...base, priceLater: e.breakEvenPrice }).hold.net, e.sellNow.net, 0.01);
// Price falls below purchase price: no ordinary income on a qualifying sale
eq('ESPP qualifying loss no ordinary', X.esppCompare({ ...base, priceLater: 80 }).hold.ordinary, 0);

// Sourcing: grant Mon 2025-01-06, move halfway, vest 2027-01-04
eq('weekdays one week', X.weekdays('2025-01-06', '2025-01-13'), 5, 0);
const r = X.rsuSourcing({ grantDate: '2025-01-06', moveDate: '2026-01-05', vests: [{ date: '2027-01-04', value: 100000 }, { date: '2025-12-01', value: 50000 }] });
eq('sourcing ~half', r.rows[0].share, 0.5, 0.01);
eq('vest before move all old state', r.rows[1].share, 1, 0);
eq('sourcing totals', r.oldState + r.newState, 150000, 0.01);
console.log(fail ? `\n${fail} failing` : '\nall passing');
process.exit(fail ? 1 : 0);
