// Site-wide switches. This is the only place payments can be turned on.
//   PAYMENTS_ENABLED: false = Backbone takes no money. The report button stays visible as a demand
//     test (clicks are counted anonymously, email optional); no checkout link is ever rendered.
//   REPORT_CHECKOUT_URL: a Stripe Payment Link, used only when PAYMENTS_ENABLED is true.
window.BACKBONE_CONFIG = Object.freeze({
  PAYMENTS_ENABLED: false,
  REPORT_CHECKOUT_URL: '',
});
