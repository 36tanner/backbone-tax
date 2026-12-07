// 2027 W-4 planner, hand-checked. Run: node test-w4.js
const T = require('./tax.js');
const W = require('./w4.js');
let fail = 0;
function eq(name, got, want, tol = 0.5) {
  const ok = Math.abs(got - want) <= tol;
  if (!ok) fail++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}: got ${(+got).toFixed(2)}, want ${(+want).toFixed(2)}`);
}

// Confirmed 2027 figures (Rev. Proc. 2026-35 coverage)
eq('2027 std single', T.FED_2027.std.single, 16600, 0);
eq('2027 std mfj', T.FED_2027.std.mfj, 33200, 0);
eq('2027 10% top mfj', T.FED_2027.brackets.mfj[0][0], 25600, 0);
// Joint brackets are double single through 32%
for (let k = 0; k < 5; k++) eq(`2027 mfj = 2x single, bracket ${k}`, T.FED_2027.brackets.mfj[k][0], 2 * T.FED_2027.brackets.single[k][0], 0);
// 2026 untouched by the year switch
eq('2026 default std', T.compute({ status: 'single', state: 'none', ytdWages: 100000 }).federal.deduction, 16100, 0);
eq('2027 SALT cap', T.saltCap(0, 2027), 40804, 0);
eq('2027 SALT phase-down', T.saltCap(610050, 2027), 40804 - 30000, 0);

// Single, $200k salary over 26 checks, $1,500 fed per check, $100k RSUs at 22%, no state
const base = { status: 'single', state: 'none', wagePerCheck: 200000 / 26, checksPerYear: 26, fedPerCheck: 1500, rsuVests: 100000 };
let p = W.plan(base);
const tax = 1280 + (52025 - 12800) * 0.12 + (109100 - 52025) * 0.22 + (208275 - 109100) * 0.24 + (264475 - 208275) * 0.32 + (283400 - 264475) * 0.35;
eq('income tax 300k single 2027', p.result.federal.incomeTax, tax);
eq('balance', p.fed.balance, tax + 900 - (39000 + 22000 + 900));
eq('4(c) per check', p.fed.extraPerCheck, (tax - 61000) / 26, 0.01);
eq('RSU rate to elect', p.rsuElection.rateToElect, 0.28, 1e-9);
eq('RSU election covers', +p.rsuElection.covers, 1, 0);
eq('fed quarter', p.fed.quarters[0].amount, (tax - 61000) / 4, 0.01);

// Safe harbor via 110% of 2026 tax: $50k prior -> $55k target, already met
p = W.plan({ ...base, priorYearTax: 50000, priorYearAgiOver150k: true });
eq('safe harbor target', p.fed.safeHarborTarget, 55000);
eq('safe harbor extra', p.fed.extraPerCheckSafeHarbor, 0);
eq('uses prior year', +p.fed.usesPriorYear, 1, 0);

// Starting mid-year: spread over 10 checks
p = W.plan({ ...base, checksLeft: 10 });
eq('mid-year 4(c)', p.fed.extraPerCheck, (tax - 61000) / 10, 0.01);

// Over-withheld -> refund, no extra
p = W.plan({ ...base, fedPerCheck: 3000, rsuVests: 0 });
eq('no extra when over-withheld', p.fed.extraPerCheck, 0);
eq('refund per check > 0', +(p.fed.refundPerCheck > 0), 1, 0);

// Salary with nothing withheld: even 37% on RSUs can't cover it
p = W.plan({ ...base, wagePerCheck: 400000 / 26, fedPerCheck: 0, rsuVests: 300000 });
eq('37% election insufficient', +p.rsuElection.covers, 0, 0);
eq('covered at 37%', p.rsuElection.coveredAt37, 300000 * 0.15);
// Over $1M, only the first $1M of vests responds to an election
p = W.plan({ ...base, rsuVests: 1500000, bonus: 200000 });
eq('electable base capped by $1M line', p.rsuElection.rateNeeded, 0.22 + p.fed.balance / 800000, 1e-9);

// California: front-loaded estimate schedule and DE 4
p = W.plan({ ...base, state: 'CA', statePerCheck: 300 });
eq('CA Sep estimate is 0', p.state.quarters[2].amount, 0);
eq('CA Jun is 40%', p.state.quarters[1].amount, Math.max(0, p.state.balance) * 0.4, 0.01);
console.log(p.state.form === 'DE 4' ? 'PASS  CA form DE 4' : (fail++, 'FAIL  CA form'));

console.log(fail ? `\n${fail} failing` : '\nall passing');
process.exit(fail ? 1 : 0);
