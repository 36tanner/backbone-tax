// Generates sample pay-stub PDFs (two common layouts) for parser tests. Run: node test/make-stubs.js
const { chromium } = require('playwright');
const path = require('path');
const css = `body{font:11px Arial;margin:30px} table{border-collapse:collapse;width:100%;margin:10px 0} td,th{padding:3px 6px;text-align:left} td.n,th.n{text-align:right} h2{font-size:14px}`;
const adp = `<style>${css}</style><h2>ACME CORP &nbsp; Earnings Statement</h2>
<p>Period Beginning: 11/16/2026 &nbsp; Period Ending: 11/30/2026 &nbsp; Pay Date: 12/04/2026</p>
<p>Taxable Marital Status: Single &nbsp; Pay frequency: Biweekly &nbsp; Work state: CA</p>
<table><tr><th>Earnings</th><th class=n>rate</th><th class=n>hours</th><th class=n>this period</th><th class=n>year to date</th></tr>
<tr><td>Regular</td><td class=n>96.15</td><td class=n>80.00</td><td class=n>7,692.31</td><td class=n>176,923.13</td></tr>
<tr><td>RSU Vest</td><td></td><td></td><td class=n>0.00</td><td class=n>120,000.00</td></tr>
<tr><td>Gross Pay</td><td></td><td></td><td class=n>7,692.31</td><td class=n>296,923.13</td></tr></table>
<table><tr><th>Deductions Statutory</th><th class=n>this period</th><th class=n>year to date</th></tr>
<tr><td>Federal Income Tax</td><td class=n>-1,402.11</td><td class=n>58,113.40</td></tr>
<tr><td>Social Security Tax</td><td class=n>-476.92</td><td class=n>11,439.00</td></tr>
<tr><td>Medicare Tax</td><td class=n>-111.54</td><td class=n>4,305.39</td></tr>
<tr><td>CA State Income Tax</td><td class=n>-598.40</td><td class=n>24,118.77</td></tr>
<tr><td>CA SDI Tax</td><td class=n>-100.00</td><td class=n>3,860.00</td></tr></table>
<table><tr><th>Taxable Wages</th><th class=n>this period</th><th class=n>year to date</th></tr>
<tr><td>Federal Taxable Wages</td><td class=n>6,830.77</td><td class=n>276,214.55</td></tr></table>`;
const workday = `<style>${css}</style><h2>Globex Inc. Pay Slip</h2>
<table><tr><td>Check Date</td><td>2026-12-05</td><td>Pay Period</td><td>Semi-Monthly</td></tr></table>
<table><tr><th>Description</th><th class=n>Current</th><th class=n>YTD</th></tr>
<tr><td>Salary</td><td class=n>9,375.00</td><td class=n>206,250.00</td></tr>
<tr><td>Bonus</td><td class=n>0.00</td><td class=n>25,000.00</td></tr>
<tr><td>Stock Award Income</td><td class=n>0.00</td><td class=n>80,500.00</td></tr></table>
<table><tr><th>Employee Taxes</th><th class=n>Current</th><th class=n>YTD</th></tr>
<tr><td>Fed Withholding</td><td class=n>2,011.50</td><td class=n>71,980.22</td></tr>
<tr><td>NY State Withholding</td><td class=n>598.00</td><td class=n>19,875.10</td></tr>
<tr><td>NYC Withholding</td><td class=n>352.40</td><td class=n>11,720.45</td></tr>
<tr><td>OASDI</td><td class=n>581.25</td><td class=n>11,439.00</td></tr></table>
<table><tr><th>Taxable Wages</th><th class=n>Current</th><th class=n>YTD</th></tr>
<tr><td>FIT Taxable Wages</td><td class=n>8,437.50</td><td class=n>291,312.75</td></tr></table>
<p>New York City resident</p>`;
(async () => {
  const b = await chromium.launch();
  for (const [name, html] of [['adp-ca', adp], ['workday-nyc', workday]]) {
    const p = await b.newPage(); await p.setContent(html);
    await p.pdf({ path: path.join(__dirname, 'fixtures', name + '.pdf'), format: 'Letter' });
  }
  await b.close(); console.log('fixtures written');
})();
