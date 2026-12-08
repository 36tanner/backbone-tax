// Site-wide money switches. The ONLY place any income path can be turned on.
// Everything is OFF by default: Backbone is free this tax season and takes no money.
// Loaded by the browser (copied to /assets/config.js at build) and by the API (require/import).
//
// Turning something on = set its flag to true AND fill in its details, then merge. Each path also
// needs a compliance check first (see README "Money switches").
(function (root) {
  const CONFIG = {
    // $49 report. Needs a Stripe Payment Link whose success URL is https://usebackbone.one/report.
    PAYMENTS_ENABLED: false,
    REPORT_CHECKOUT_URL: '',

    // Referral links (paid per signup). Rendered only when AFFILIATES_ENABLED is true AND an offer is
    // filled in. Every placement shows the disclosure below.
    AFFILIATES_ENABLED: false,
    AFFILIATE_DISCLOSURE: 'Backbone may earn a referral fee if you sign up. It never changes our numbers.',
    // { name: 'Bank name', url: 'https://...referral...', note: 'High-yield savings, about X% APY' }
    SAVINGS_OFFER: null,
    // [{ name: 'FreeTaxUSA', url: 'https://...referral...', note: 'Free federal filing' }]
    TAX_SOFTWARE_OFFERS: [],

    // CPA / advisor introductions with a fee. When on, matching partners are suggested in the owner's
    // lead email and the request form shows the fee disclosure.
    LEAD_FEES_ENABLED: false,
    LEAD_FEE_DISCLOSURE: 'Backbone may receive a referral fee from the professional we introduce. It doesn\'t cost you anything.',
    // [{ name: 'Jane Doe, CPA', firm: 'Doe Tax', email: 'jane@example.com', states: ['CA', 'NY'] }]
    PARTNERS: [],

    // Embeddable "check your RSU taxes" widget for advisors' and CPAs' own sites (/embed.js).
    EMBED_ENABLED: false,

    // Backbone Plus subscription (reminders + full report + January W-4 rerun). Also needs
    // PAYMENTS_ENABLED and a Stripe subscription Payment Link.
    PLUS_ENABLED: false,
    PLUS_PRICE_TEXT: '$39 a year',
    PLUS_CHECKOUT_URL: '',

    // One sponsor line at the bottom of reminder emails.
    // { name: 'Sponsor', line: 'One sentence about the sponsor.', url: 'https://...' }
    SPONSOR_ENABLED: false,
    SPONSOR: null,
  };
  const frozen = Object.freeze(CONFIG);
  if (typeof module !== 'undefined' && module.exports) module.exports = frozen;
  else root.BACKBONE_CONFIG = frozen;
})(typeof self !== 'undefined' ? self : this);
