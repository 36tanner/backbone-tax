// POST /api/track  { event, page, source }
// Anonymous demand counter for the report test. Stores only the event name, the page path,
// the referring site (bare hostname or utm_source) and a timestamp: no inputs, no email, no IP,
// no user agent.
import { put } from '@vercel/blob';
import { randomUUID } from 'node:crypto';

const EVENTS = new Set(['report_click', 'report_signup']);
const PAGE_RE = /^\/[a-z0-9\-/]{0,60}$/;
const SOURCE_RE = /^[a-z0-9._-]{1,60}$/;

export default async function handler(req, res) {
  if (req.method !== 'POST') return res.status(405).json({ ok: false });
  let body = req.body;
  if (typeof body === 'string') { try { body = JSON.parse(body); } catch { body = {}; } }
  body = body || {};

  const event = String(body.event || '');
  if (!EVENTS.has(event)) return res.status(400).json({ ok: false });
  const pageIn = String(body.page || '').toLowerCase();
  const sourceIn = String(body.source || '').toLowerCase();
  const page = PAGE_RE.test(pageIn) ? pageIn : 'unknown';
  const source = SOURCE_RE.test(sourceIn) ? sourceIn : 'unknown';

  try {
    await put(`events/${event}/${Date.now()}-${randomUUID()}.json`,
      JSON.stringify({ event, page, source, at: new Date().toISOString() }),
      { access: 'private', contentType: 'application/json', addRandomSuffix: false });
  } catch (e) {
    console.error('track failed', e && e.message);
    return res.status(500).json({ ok: false });
  }
  return res.status(200).json({ ok: true });
}
