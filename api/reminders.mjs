// POST /api/reminders  { email, state, status, salary, vests: [{ date, value }], website }
// Saves a vest schedule and emails a confirmation. One record per email (re-submitting replaces it).
import { put } from '@vercel/blob';
import { createHash, randomBytes } from 'node:crypto';
import { EMAIL_RE, STATE_CODES, SITE, readBody, clean, escHtml, sendEmail } from './_lib/common.mjs';
import { setAside } from './_lib/reminder-math.mjs';

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
export const idFor = (email) => createHash('sha256').update('backbone-reminders:' + email).digest('hex').slice(0, 32);

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).json({ ok: false, error: 'POST only' });
  const b = readBody(req);
  if (b.website) return res.status(200).json({ ok: true });

  const email = clean(b.email, 254).toLowerCase();
  if (!EMAIL_RE.test(email)) return res.status(400).json({ ok: false, error: 'Enter a valid email.' });
  const today = new Date().toISOString().slice(0, 10);
  const vests = (Array.isArray(b.vests) ? b.vests : []).slice(0, 24)
    .map((v) => ({ date: clean(v && v.date, 10), value: Math.max(0, Math.min(1e8, +(v && v.value) || 0)) }))
    .filter((v) => DATE_RE.test(v.date) && v.value > 0 && v.date >= today)
    .sort((a, b2) => a.date.localeCompare(b2.date));
  if (!vests.length) return res.status(400).json({ ok: false, error: 'Add at least one upcoming vest with a date and value.' });

  const rec = {
    email,
    state: STATE_CODES.has(b.state) ? b.state : 'none',
    status: b.status === 'mfj' ? 'mfj' : 'single',
    salary: Math.max(0, Math.min(1e8, +b.salary || 0)),
    vests: vests.map((v) => ({ ...v, sent: false })),
    token: randomBytes(16).toString('hex'),
    createdAt: new Date().toISOString(),
  };
  const id = idFor(email);
  try {
    await put(`reminders/${id}.json`, JSON.stringify(rec), {
      access: 'private', contentType: 'application/json', addRandomSuffix: false, allowOverwrite: true,
    });
  } catch (e) {
    console.error('reminder put failed', e && e.message);
    return res.status(500).json({ ok: false, error: 'Could not save right now. Try again in a minute.' });
  }

  const unsub = `${SITE}/api/unsubscribe?id=${id}&t=${rec.token}`;
  const list = rec.vests.map((v) => {
    const s = setAside(rec, v);
    return `${v.date}: $${Math.round(v.value).toLocaleString('en-US')} vest, set aside about $${Math.round(s.amount).toLocaleString('en-US')}`;
  });
  await sendEmail({
    to: email,
    subject: `Vest reminders set: ${rec.vests.length} upcoming`,
    text: `You'll get an email a week before each of these vests:\n\n${list.join('\n')}\n\nThe set-aside is the tax the standard 22% withholding won't cover at your bracket.\n\nStop these emails: ${unsub}`,
    html: `<p>You'll get an email a week before each of these vests:</p><ul>${list.map((l) => `<li>${escHtml(l)}</li>`).join('')}</ul>` +
      `<p>The set-aside is the tax the standard 22% withholding won't cover at your bracket.</p>` +
      `<p style="color:#6b717b;font-size:13px"><a href="${unsub}">Stop these emails</a></p>`,
  }).catch(() => false);

  return res.status(200).json({ ok: true, count: rec.vests.length });
}
