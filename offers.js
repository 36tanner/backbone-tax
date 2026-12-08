// Renders income placements from config.js. Every function returns '' (or null) unless its switch
// is on AND its details are filled in, so a half-configured offer never shows.
(function (root) {
  'use strict';
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const httpsUrl = (u) => typeof u === 'string' && /^https:\/\/[^\s"<>]+$/.test(u);
  const usd = (x) => '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const rel = 'sponsored noopener noreferrer';

  // "Park what you owe" savings offer, shown next to a balance due.
  function savingsHtml(cfg, amount) {
    const o = cfg && cfg.SAVINGS_OFFER;
    if (!cfg || cfg.AFFILIATES_ENABLED !== true || !o || !o.name || !httpsUrl(o.url) || !(amount >= 100)) return '';
    return '<div class="offer"><p class="offer-k">Until April</p>' +
      `<p>Keep the ${usd(amount)} somewhere it earns interest until you pay it. <a href="${esc(o.url)}" rel="${rel}" target="_blank">${esc(o.name)}</a>${o.note ? ': ' + esc(o.note) : ''}.</p>` +
      `<p class="offer-disclosure">${esc(cfg.AFFILIATE_DISCLOSURE)}</p></div>`;
  }
  function savingsText(cfg, amount) {
    const o = cfg && cfg.SAVINGS_OFFER;
    if (!cfg || cfg.AFFILIATES_ENABLED !== true || !o || !o.name || !httpsUrl(o.url) || !(amount >= 100)) return '';
    return `Keep the ${usd(amount)} earning interest until April: ${o.name}${o.note ? ' (' + o.note + ')' : ''} ${o.url}\n${cfg.AFFILIATE_DISCLOSURE}`;
  }

  // Tax software links under the filing guide's result.
  function taxSoftwareHtml(cfg) {
    const list = (cfg && Array.isArray(cfg.TAX_SOFTWARE_OFFERS) ? cfg.TAX_SOFTWARE_OFFERS : []).filter((o) => o && o.name && httpsUrl(o.url));
    if (!cfg || cfg.AFFILIATES_ENABLED !== true || !list.length) return '';
    return '<div class="offer"><p class="offer-k">Ready to file?</p><ul class="offer-list">' +
      list.map((o) => `<li><a href="${esc(o.url)}" rel="${rel}" target="_blank">${esc(o.name)}</a>${o.note ? ': ' + esc(o.note) : ''}</li>`).join('') +
      `</ul><p class="offer-disclosure">${esc(cfg.AFFILIATE_DISCLOSURE)}</p></div>`;
  }

  // Disclosure shown on the CPA request form when introductions carry a fee.
  function leadFeeDisclosure(cfg) {
    return cfg && cfg.LEAD_FEES_ENABLED === true ? String(cfg.LEAD_FEE_DISCLOSURE || '') : '';
  }

  // Partners who cover a state (for the owner's lead email). Never shown to users.
  function matchPartners(cfg, state) {
    if (!cfg || cfg.LEAD_FEES_ENABLED !== true || !Array.isArray(cfg.PARTNERS)) return [];
    const st = state === 'NYC' ? 'NY' : state;
    return cfg.PARTNERS.filter((p) => p && p.name && Array.isArray(p.states) && p.states.includes(st));
  }

  function plusCheckoutUrl(cfg) {
    return cfg && cfg.PLUS_ENABLED === true && cfg.PAYMENTS_ENABLED === true && httpsUrl(cfg.PLUS_CHECKOUT_URL) ? cfg.PLUS_CHECKOUT_URL : '';
  }

  function sponsorText(cfg) {
    const s = cfg && cfg.SPONSOR;
    if (!cfg || cfg.SPONSOR_ENABLED !== true || !s || !s.name || !s.line || !httpsUrl(s.url)) return '';
    return `Sponsored by ${s.name}: ${s.line} ${s.url}`;
  }
  function sponsorHtml(cfg) {
    const s = cfg && cfg.SPONSOR;
    if (!sponsorText(cfg)) return '';
    return `<p style="color:#6b717b;font-size:13px">Sponsored by <a href="${esc(s.url)}" rel="${rel}">${esc(s.name)}</a>: ${esc(s.line)}</p>`;
  }

  const api = { savingsHtml, savingsText, taxSoftwareHtml, leadFeeDisclosure, matchPartners, plusCheckoutUrl, sponsorText, sponsorHtml, httpsUrl };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Offers = api;
})(typeof self !== 'undefined' ? self : this);
