// Backbone Plus: shows checkout only when PLUS_ENABLED, PAYMENTS_ENABLED and a checkout link are all set.
// Otherwise it's a demand test: optional email, nothing for sale.
(function () {
  'use strict';
  const cfg = window.BACKBONE_CONFIG || {};
  const el = document.getElementById('plusAction');
  const url = window.Offers ? Offers.plusCheckoutUrl(cfg) : '';
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  if (url) {
    el.innerHTML = `<p><a class="btn" href="${esc(url)}">Get Plus · ${esc(cfg.PLUS_PRICE_TEXT || '')}</a></p>`;
    return;
  }
  el.innerHTML = '<p>Plus isn\'t available yet. Everything on Backbone is free this tax season.</p>' +
    '<form id="plusForm" class="report-form" novalidate><input class="input" type="email" id="plusEmail" placeholder="you@company.com (optional)" aria-label="Email address (optional)"><button class="btn" type="submit">Tell me when it\'s ready</button></form>' +
    '<p class="report-note" id="plusStatus" role="status"></p>';
  document.getElementById('plusForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const email = document.getElementById('plusEmail').value.trim();
    const status = document.getElementById('plusStatus');
    if (!email) { status.textContent = 'No problem. Thanks for your interest.'; return; }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) { status.textContent = 'Enter a valid email address.'; return; }
    status.textContent = 'Saving…';
    try {
      const res = await fetch('/api/subscribe', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email, state: '', source: 'plus', website: '' }) });
      const data = await res.json().catch(() => ({}));
      status.textContent = res.ok && data.ok ? 'Thanks. I\'ll email you when Plus is ready.' : (data.error || 'Something went wrong. Please try again.');
    } catch (err) { status.textContent = 'Network error. Please try again.'; }
  });
})();
