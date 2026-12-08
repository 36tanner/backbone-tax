// Money switches: everything off by default, and nothing renders half-configured. Run: node test-offers.js
const CONFIG = require('./config.js');
const O = require('./offers.js');
let fail = 0;
const ok = (name, cond) => { if (!cond) fail++; console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}`); };

// Defaults: Backbone takes no money and shows no paid placements.
for (const k of ['PAYMENTS_ENABLED', 'AFFILIATES_ENABLED', 'LEAD_FEES_ENABLED', 'EMBED_ENABLED', 'PLUS_ENABLED', 'SPONSOR_ENABLED']) ok(`${k} is false by default`, CONFIG[k] === false);
ok('config is frozen', Object.isFrozen(CONFIG));
ok('no savings offer by default', O.savingsHtml(CONFIG, 5000) === '' && O.savingsText(CONFIG, 5000) === '');
ok('no tax software offers by default', O.taxSoftwareHtml(CONFIG) === '');
ok('no lead-fee disclosure by default', O.leadFeeDisclosure(CONFIG) === '');
ok('no partner matches by default', O.matchPartners(CONFIG, 'CA').length === 0);
ok('no Plus checkout by default', O.plusCheckoutUrl(CONFIG) === '');
ok('no sponsor by default', O.sponsorText(CONFIG) === '' && O.sponsorHtml(CONFIG) === '');

// Switched on, but details missing: still nothing.
const half = { ...CONFIG, AFFILIATES_ENABLED: true, SPONSOR_ENABLED: true, PLUS_ENABLED: true };
ok('enabled without an offer shows nothing', O.savingsHtml(half, 5000) === '' && O.taxSoftwareHtml(half) === '');
ok('sponsor enabled without details shows nothing', O.sponsorText(half) === '');
ok('Plus needs payments on too', O.plusCheckoutUrl({ ...half, PLUS_CHECKOUT_URL: 'https://buy.stripe.com/x' }) === '');

// Fully configured.
const on = { ...CONFIG, AFFILIATES_ENABLED: true, SAVINGS_OFFER: { name: 'Bank <A>', url: 'https://example.com/ref', note: '4% APY' },
  TAX_SOFTWARE_OFFERS: [{ name: 'FileCo', url: 'https://example.com/file' }, { name: 'Bad', url: 'http://insecure.example.com' }],
  LEAD_FEES_ENABLED: true, PARTNERS: [{ name: 'Jane Doe, CPA', states: ['CA', 'NY'] }, { name: 'TX Only', states: ['TX'] }],
  PAYMENTS_ENABLED: true, PLUS_ENABLED: true, PLUS_CHECKOUT_URL: 'https://buy.stripe.com/x',
  SPONSOR_ENABLED: true, SPONSOR: { name: 'Sponsor', line: 'One line.', url: 'https://example.com/s' } };
const sv = O.savingsHtml(on, 5000);
ok('savings offer renders with disclosure', sv.includes('https://example.com/ref') && sv.includes(on.AFFILIATE_DISCLOSURE));
ok('savings offer escapes names', sv.includes('Bank &lt;A&gt;') && !sv.includes('<A>'));
ok('savings offer marks links sponsored', sv.includes('rel="sponsored'));
ok('no savings offer under $100', O.savingsHtml(on, 50) === '');
const ts = O.taxSoftwareHtml(on);
ok('tax software renders https offers only', ts.includes('FileCo') && !ts.includes('insecure'));
ok('lead-fee disclosure when on', O.leadFeeDisclosure(on) === on.LEAD_FEE_DISCLOSURE);
ok('partners matched by state (NYC counts as NY)', O.matchPartners(on, 'NYC').map((p) => p.name).join() === 'Jane Doe, CPA');
ok('Plus checkout when everything is set', O.plusCheckoutUrl(on) === 'https://buy.stripe.com/x');
ok('sponsor line when set', O.sponsorText(on).startsWith('Sponsored by Sponsor'));

console.log(fail ? `\n${fail} failing` : '\nall passing');
process.exit(fail ? 1 : 0);
