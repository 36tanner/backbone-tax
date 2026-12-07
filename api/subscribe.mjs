// POST /api/subscribe  { email, state, source, website }
// Stores one private JSON blob per signup. No calculator inputs are stored.
import { put } from '@vercel/blob';
import { randomUUID } from 'node:crypto';

const EMAIL_RE = /^[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{2,}$/;
const STATES = new Set(['CA', 'NY', 'NYC', 'NJ', 'MA', 'IL', 'none', '']);

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).json({ ok: false, error: 'POST only' });
  let body = req.body;
  if (typeof body === 'string') { try { body = JSON.parse(body); } catch { body = {}; } }
  body = body || {};

  // Honeypot: real users never fill the hidden "website" field.
  if (body.website) return res.status(200).json({ ok: true });

  const email = String(body.email || '').trim().toLowerCase();
  if (email.length > 254 || !EMAIL_RE.test(email)) return res.status(400).json({ ok: false, error: 'Enter a valid email.' });
  const state = STATES.has(body.state) ? body.state : '';
  const source = String(body.source || '').slice(0, 40);

  const record = { email, state, source, createdAt: new Date().toISOString() };
  try {
    await put(`signups/${Date.now()}-${randomUUID()}.json`, JSON.stringify(record), {
      access: 'private', contentType: 'application/json', addRandomSuffix: false,
    });
  } catch (e) {
    console.error('blob put failed', e && e.message);
    return res.status(500).json({ ok: false, error: 'Could not save right now. Try again in a minute.' });
  }
  return res.status(200).json({ ok: true });
}
