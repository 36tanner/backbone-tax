// Posts any <form data-lead="client|pro"> to /api/lead. Field ids map to payload keys via data-key.
(function () {
  'use strict';
  function wire(form) {
    if (form.dataset.wired) return;
    form.dataset.wired = '1';
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const status = form.querySelector('.status');
      const btn = form.querySelector('button[type=submit]');
      const body = { kind: form.dataset.lead, source: form.dataset.source || '' };
      form.querySelectorAll('[data-key]').forEach((el) => { body[el.dataset.key] = el.value; });
      status.classList.remove('err');
      if (!body.name || !body.name.trim()) { status.textContent = 'Enter your name.'; status.classList.add('err'); return; }
      if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(body.email || '')) { status.textContent = 'Enter a valid email address.'; status.classList.add('err'); return; }
      btn.disabled = true; status.textContent = 'Sending…';
      try {
        const res = await fetch('/api/lead', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const data = await res.json().catch(() => ({}));
        if (res.ok && data.ok) {
          form.querySelectorAll('input, textarea, select, button').forEach((el) => { el.disabled = true; });
          status.textContent = form.dataset.done || "Thanks. We'll be in touch within two business days.";
          form.dispatchEvent(new CustomEvent('lead:done', { bubbles: true }));
          return;
        }
        status.textContent = data.error || 'Something went wrong. Please try again.';
      } catch (err) { status.textContent = 'Network error. Please try again.'; }
      status.classList.add('err');
      btn.disabled = false;
    });
  }
  window.BackboneLead = { wire };
  document.querySelectorAll('form[data-lead]').forEach(wire);
})();
