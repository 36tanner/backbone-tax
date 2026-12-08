// POST /api/lead
//   kind "client": { name, email, state, situation, income, website }   someone asking to be matched with a CPA
//   kind "pro":    { name, email, firm, credential, states, site, website } a tax pro applying to be listed
// Stored privately; the owner gets an email when Resend is configured.
import { put } from '@vercel/blob';
import { randomUUID } from 'node:crypto';
import { EMAIL_RE, STATE_CODES, OWNER_EMAIL, readBody, clean, escHtml, sendEmail } from './_lib/common.mjs';
import SITE_CONFIG from '../config.js';
import Offers from '../offers.js';

const INCOMES = new Set(['under-250k', '250k-500k', '500k-1m', 'over-1m', '']);

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).json({ ok: false, error: 'POST only' });
  const b = readBody(req);
  if (b.website) return res.status(200).json({ ok: true }); // honeypot

  const kind = b.kind === 'pro' ? 'pro' : 'client';
  const email = clean(b.email, 254).toLowerCase();
  if (!EMAIL_RE.test(email)) return res.status(400).json({ ok: false, error: 'Enter a valid email.' });
  const name = clean(b.name, 100);
  if (!name) return res.status(400).json({ ok: false, error: 'Enter your name.' });

  const record = kind === 'client'
    ? { kind, name, email, state: STATE_CODES.has(b.state) ? b.state : '', income: INCOMES.has(b.income) ? b.income : '',
        situation: clean(b.situation, 1500), source: clean(b.source, 40) }
    : { kind, name, email, firm: clean(b.firm, 120), credential: clean(b.credential, 40), states: clean(b.states, 200),
        site: clean(b.site, 200), notes: clean(b.notes, 1500) };
  record.createdAt = new Date().toISOString();

  try {
    await put(`leads/${kind}/${Date.now()}-${randomUUID()}.json`, JSON.stringify(record), {
      access: 'private', contentType: 'application/json', addRandomSuffix: false,
    });
  } catch (e) {
    console.error('lead put failed', e && e.message);
    return res.status(500).json({ ok: false, error: 'Could not save right now. Try again in a minute.' });
  }

  // With lead fees on, suggest partners who cover this state (owner's email only; never shown to users).
  const partners = kind === 'client' ? Offers.matchPartners(SITE_CONFIG, record.state) : [];
  if (partners.length) record.suggestedPartners = partners.map((p) => `${p.name}${p.firm ? ' (' + p.firm + ')' : ''}`).join('; ');
  const rows = Object.entries(record).map(([k, v]) => `<tr><td><b>${escHtml(k)}</b></td><td>${escHtml(v)}</td></tr>`).join('');
  await sendEmail({
    to: process.env.NOTIFY_EMAIL || OWNER_EMAIL,
    subject: kind === 'client' ? `New CPA match request: ${record.state || 'no state'}, ${record.income || 'income n/a'}` : `New tax pro application: ${record.firm || name}`,
    html: `<table>${rows}</table>`,
    text: Object.entries(record).map(([k, v]) => `${k}: ${v}`).join('\n'),
    replyTo: email,
  }).catch(() => false);

  return res.status(200).json({ ok: true });
}
