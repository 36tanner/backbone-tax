// Published test cases. Each case's `measure` pulls the numbers to compare from the engine result.
// Used by scripts/build.js (accuracy page) and test.js.

const CASES = [
  {
    name: 'Single, California, $200k salary + $150k RSUs',
    detail: 'Default W-4, no pre-tax deductions. Withheld $36,734 federal on salary plus $33,000 (22%) on RSUs; $15,790 California on salary plus $15,345 (10.23%) on RSUs.',
    source: 'Independent line-by-line calculation from 2026 IRS, FTB and EDD figures. Itemizes $31,135 of California withholding plus $4,550 of SDI.',
    input: { status: 'single', state: 'CA', ytdWages: 350000, ytdFedWithheld: 69734, ytdStateWithheld: 31135, ytdSupplemental: 150000, paychecksLeft: 0 },
    expected: [
      { label: 'Federal', value: 9045, tolerance: 1, balance: true },
      { label: 'California', value: -2817, tolerance: 5, balance: true },
    ],
    measure: (r) => [
      { label: 'Federal', value: r.federal.balance, balance: true },
      { label: 'California', value: r.state.balance, balance: true },
    ],
  },
  {
    name: 'Single, no state income tax, $300k wages',
    detail: 'Withheld $66,000 federal. Takes the $16,100 standard deduction.',
    source: 'Hand calculation from 2026 brackets (Rev. Proc. 2025-32) plus 0.9% Additional Medicare tax.',
    input: { status: 'single', state: 'none', ytdWages: 300000, ytdFedWithheld: 66000, ytdSupplemental: 150000, paychecksLeft: 0 },
    expected: [{ label: 'Federal', value: 2134, tolerance: 1, balance: true }],
    measure: (r) => [{ label: 'Federal', value: r.federal.balance, balance: true }],
  },
  {
    name: 'Married filing jointly, two earners at $180k each',
    detail: 'Neither employer withholds Additional Medicare tax because each paycheck stays under $200k, but the couple owes 0.9% on the $110k above the $250k joint threshold.',
    source: 'Form 8959 rules.',
    input: { status: 'mfj', state: 'none', ytdWages: 180000, spouseWages: 180000, paychecksLeft: 0 },
    expected: [{ label: 'Additional Medicare owed', value: 990, tolerance: 1 }],
    measure: (r) => [{ label: 'Additional Medicare owed', value: r.federal.addlMedicareOwed }],
  },
];

module.exports = { CASES };
