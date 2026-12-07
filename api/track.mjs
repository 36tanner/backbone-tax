// POST /api/track  { event, bucket }
// Anonymous demand counter for the paid-report test. Stores only the event name,
// a coarse balance range and a timestamp: no inputs, no email, no IP.
import { put } from '@vercel/blob';
import { randomUUID } from 'node:crypto';

const EVENTS = new Set(['report_click', 'report_signup']);
const BUCKETS = new Set(['none', 'under-5k', '5k-20k', 'over-20k', '']);

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).json({ ok: false });
  let body = req.body;
  if (typeof body === 'string') { try { body = JSON.parse(body); } catch { body = {}; } }
  body = body || {};

  const event = String(body.event || '');
  if (!EVENTS.has(event)) return res.status(400).json({ ok: false });
  const bucket = BUCKETS.has(body.bucket) ? body.bucket : '';

  try {
    await put(`events/${event}/${Date.now()}-${randomUUID()}.json`,
      JSON.stringify({ event, bucket, at: new Date().toISOString() }),
      { access: 'private', contentType: 'application/json', addRandomSuffix: false });
  } catch (e) {
    console.error('track failed', e && e.message);
    return res.status(500).json({ ok: false });
  }
  return res.status(200).json({ ok: true });
}
