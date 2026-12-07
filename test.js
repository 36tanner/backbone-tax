// Hand-checked cases. Run: node test.js
const T = require('./tax.js');
let fail = 0;
function eq(name, got, want, tol = 0.5) {
  const ok = Math.abs(got - want) <= tol;
  if (!ok) fail++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}: got ${got.toFixed(2)}, want ${want.toFixed(2)}`);
}

// 1. Federal bracket math, single, $200k taxable
eq('fed single 200k taxable', T.bracketTax(200000, T.FED.brackets.single), 40598);

// 2. Single, $300k wages, no state, withheld exactly 22% flat on everything (worst case)
let r = T.compute({ status: 'single', state: 'none', ytdWages: 300000, ytdFedWithheld: 66000, ytdSupplemental: 150000 });
eq('fed income tax 300k single', r.federal.incomeTax, 68134.25);
eq('addl medicare owed', r.federal.addlMedicareOwed, 900);
eq('addl medicare withheld', r.federal.addlMedicareWithheld, 900);
eq('balance due', r.federal.balance, 68134.25 + 900 - (66000 + 900));

// 3. Remaining vest crosses the $1M supplemental line
eq('vest over $1M supplemental', T.rsuFederalWithholding(200000, 900000), 100000 * 0.22 + 100000 * 0.37);

// 4. Safe harbor: prior-year tax lower than 90% of current, AGI over 150k -> 110%
r = T.compute({ status: 'single', state: 'none', ytdWages: 400000, ytdFedWithheld: 80000, priorYearTax: 70000, priorYearAgiOver150k: true });
eq('safe harbor target = 110% prior', r.federal.safeHarborTarget, 77000);
eq('safe harbor gap', r.federal.safeHarborGap, 0, 1); // 80k + addl medicare wh already above 77k

// 5. MFJ Additional Medicare: two earners at $180k each -> employer withholds 0, owed (360k-250k)*0.9%
r = T.compute({ status: 'mfj', state: 'none', ytdWages: 180000, spouseWages: 180000 });
eq('mfj addl medicare owed', r.federal.addlMedicareOwed, 990);
eq('mfj addl medicare withheld', r.federal.addlMedicareWithheld, 0);

// 6. CA: 2026 std deduction and 1% bracket as published by FTB
eq('CA 2026 std deduction', T.CA.std.single, 5900, 0);
eq('CA 2026 1% bracket top', T.CA.brackets.single[0][0], 11456, 0);
eq('CA tax single 250k (bracket math)', T.stateTax('CA', 'single', 250000).tax,
  T.bracketTax(250000 - 5900, T.CA.brackets.single) - 153);

// 7. NYC adds city tax on top of NY
const ny = T.stateTax('NY', 'single', 200000).tax, nyc = T.stateTax('NYC', 'single', 200000).tax;
eq('NYC city portion', nyc - ny, T.bracketTax(192000, T.NYC.brackets.single));

// 8. Competitive-research ground truth (Dec 7, 2026): single, CA, $200k salary + $150k RSUs, all paid.
//    Withholding: fed $36,734 salary + $33,000 RSU; CA $15,790 salary + $15,345 RSU. SDI 1.3% = $4,550.
//    Correct: federal itemizes ($31,135 CA wh + $4,550 SDI = $35,685 < $40,400 cap) -> owe $9,045.
//    CA ground truth $28,319 tax -> $2,817 refund (allow tolerance: our 2026 CA brackets are estimated).
r = T.compute({ status: 'single', state: 'CA', ytdWages: 350000, ytdFedWithheld: 69734, ytdStateWithheld: 31135, ytdSupplemental: 150000, paychecksLeft: 0 });
eq('research case: itemizes', r.federal.itemized ? 1 : 0, 1, 0);
eq('research case: SALT allowed', r.federal.saltAllowed, 35685);
eq('research case: federal income tax', r.federal.incomeTax, 78779.5, 1);
eq('research case: federal balance', r.federal.balance, 9045.5, 1);
eq('research case: CA balance (refund)', r.state.balance, -2817, 60);

// 9. SALT cap phase-down: MAGI $600k -> 40,400 - 0.3*95,000 = 11,900; MAGI $700k -> floor 10,000
eq('SALT cap at 600k', T.saltCap(600000), 11900);
eq('SALT cap at 700k', T.saltCap(700000), 10000);

// New states
eq('NJ single 300k', T.stateTax('NJ', 'single', 300000).tax,
  20000 * 0.014 + 15000 * 0.0175 + 5000 * 0.035 + 35000 * 0.05525 + (299000 - 75000) * 0.0637);
eq('MA single 300k', T.stateTax('MA', 'single', 300000).tax, (300000 - 4400) * 0.05);
eq('MA surtax over threshold', T.stateTax('MA', 'single', 2000000).tax, (2000000 - 4400) * 0.05 + (2000000 - 4400 - 1108050) * 0.04);
eq('IL exemption phased out over 250k', T.stateTax('IL', 'single', 300000).tax, 300000 * 0.0495);
eq('IL exemption under 250k', T.stateTax('IL', 'single', 100000).tax, (100000 - 2850) * 0.0495);
eq('IL vest withholding rate', T.STATES.IL.supplementalRate, 0.0495, 0);

// RSU shortfall: exact bracket math. $150k salary + $100k RSUs, single, no state:
// tax(233,900 taxable) - tax(133,900) = 26,570; minus 22% withheld = 4,570
eq('rsuShortfall exact', T.rsuShortfall({ status: 'single', state: 'none', salary: 150000, rsu: 100000 }).total, 4570);

console.log(fail ? `\n${fail} failing` : '\nall passing');
process.exit(fail ? 1 : 0);
