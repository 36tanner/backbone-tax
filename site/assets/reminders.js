// Vest reminder signup with a live preview of each email's set-aside number.
(function () {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const parseMoney = (v) => { const x = parseFloat(String(v).replace(/[^0-9.]/g, '')); return Number.isFinite(x) ? x : 0; };
  const usd = (x) => '$' + Math.round(Math.abs(x)).toLocaleString('en-US');
  const fmtDate = (s) => new Date(s + 'T12:00:00Z').toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  let rows = 0;

  function addRows(n) {
    let html = '';
    for (let k = 0; k < n && rows < 24; k++) {
      rows++;
      html += `<div class="field"><label for="vd${rows}">Vest ${rows} date</label><input class="input" type="date" id="vd${rows}"></div>` +
        `<div class="field"><label for="vv${rows}">Value</label><div class="money"><input class="input" id="vv${rows}" inputmode="decimal" placeholder="${rows === 1 ? '25,000' : ''}"></div></div>`;
    }
    $('vestRows').insertAdjacentHTML('beforeend', html);
    if (rows >= 24) $('addRows').classList.add('hidden');
  }

  function vests() {
    const out = [], today = new Date().toISOString().slice(0, 10);
    for (let k = 1; k <= rows; k++) {
      const d = $('vd' + k).value, v = parseMoney($('vv' + k).value);
      if (d && v > 0 && d >= today) out.push({ date: d, value: v });
    }
    return out.sort((a, b) => a.date.localeCompare(b.date));
  }

  function setAside(all, v) {
    const year = v.date.slice(0, 4);
    const rsu = all.filter((x) => x.date.startsWith(year)).reduce((a, x) => a + x.value, 0);
    const s = TrueUp.rsuShortfall({ year: year === '2027' ? 2027 : 2026, status: $('status').value, state: $('state').value, salary: parseMoney($('salary').value), rsu });
    return rsu > 0 ? s.total * (v.value / rsu) : 0;
  }

  function render() {
    const vs = vests();
    if (!vs.length || !parseMoney($('salary').value)) {
      $('out').innerHTML = '<p class="result-label">Set aside per vest</p><p class="result-empty">Add your salary and a vest to preview the reminders.</p>';
      return;
    }
    const amounts = vs.map((v) => setAside(vs, v));
    const total = amounts.reduce((a, b) => a + b, 0);
    $('out').innerHTML = '<p class="result-label">Set aside across these vests</p>' +
      `<p class="result-figure">${usd(total)}</p><p class="result-sub">that 22% withholding won't cover</p>` +
      '<table class="ledger"><caption>Each reminder will say</caption>' +
      vs.map((v, k) => `<tr><td>${fmtDate(v.date)}<span class="note">${usd(v.value)} vest</span></td><td>${usd(amounts[k])}</td></tr>`).join('') + '</table>';
  }

  async function submit(e) {
    e.preventDefault();
    const status = $('remStatus'), btn = e.currentTarget.querySelector('button[type=submit]');
    const email = $('email').value.trim();
    status.classList.remove('err');
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email)) { status.textContent = 'Enter a valid email address.'; status.classList.add('err'); return; }
    if (!vests().length) { status.textContent = 'Add at least one upcoming vest.'; status.classList.add('err'); return; }
    btn.disabled = true; status.textContent = 'Saving…';
    try {
      const res = await fetch('/api/reminders', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, state: $('state').value, status: $('status').value, salary: parseMoney($('salary').value), vests: vests(), website: $('website').value }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) { status.textContent = `Almost done: we sent a confirmation link to ${email}. Click it to start your ${data.count} reminder${data.count === 1 ? '' : 's'}.`; }
      else { status.textContent = data.error || 'Something went wrong. Please try again.'; status.classList.add('err'); }
    } catch (err) { status.textContent = 'Network error. Please try again.'; status.classList.add('err'); }
    btn.disabled = false;
  }

  addRows(4);
  $('addRows').addEventListener('click', () => addRows(4));
  $('rem').addEventListener('input', render);
  $('rem').addEventListener('submit', submit);
  $('rem').addEventListener('focusout', (e) => {
    const el = e.target;
    if (el.closest && el.closest('.money') && el.value.trim()) el.value = parseMoney(el.value).toLocaleString('en-US', { maximumFractionDigits: 2 });
  });
  render();
})();
