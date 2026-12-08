// Backbone partner widget. Paste on a partner site:
//   <script src="https://usebackbone.one/assets/embed.js" data-partner="your-firm" async></script>
// Renders a small card linking to the free RSU year-end check, tagged with the partner's name.
// Does nothing while EMBED_ENABLED is false in config.js (the flag is baked in at build time).
(function () {
  'use strict';
  var ENABLED = __EMBED_ENABLED__;
  if (!ENABLED) return;
  var script = document.currentScript;
  if (!script || !script.parentNode) return;
  var partner = String(script.getAttribute('data-partner') || 'partner').toLowerCase().replace(/[^a-z0-9-]/g, '').slice(0, 40) || 'partner';
  var url = 'https://usebackbone.one/?utm_source=embed-' + partner;
  var card = document.createElement('a');
  card.href = url;
  card.target = '_blank';
  card.rel = 'noopener';
  card.style.cssText = 'display:block;max-width:420px;padding:16px 18px;border:1px solid #d3d0c6;border-radius:10px;background:#fff;color:#15171a;text-decoration:none;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif';
  var title = document.createElement('strong');
  title.textContent = 'Will you owe tax on your RSUs in April?';
  title.style.cssText = 'display:block;font-size:16px;margin-bottom:4px';
  var body = document.createElement('span');
  body.textContent = 'Free check from your pay stub. Runs in your browser; nothing is uploaded.';
  body.style.cssText = 'display:block;color:#3d434c';
  var cta = document.createElement('span');
  cta.textContent = 'Check my numbers →';
  cta.style.cssText = 'display:inline-block;margin-top:10px;color:#004225;font-weight:600';
  card.appendChild(title); card.appendChild(body); card.appendChild(cta);
  script.parentNode.insertBefore(card, script);
})();
