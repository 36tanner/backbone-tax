// GET /api/unsubscribe?id=...&t=...  Deletes a reminder schedule.
import { get, del } from '@vercel/blob';

const page = (msg) => `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Backbone</title>
<body style="font:16px/1.5 system-ui,sans-serif;max-width:480px;margin:80px auto;padding:0 16px;color:#15171a;background:#fafaf7">
<p>${msg}</p><p><a href="/" style="color:#0f5c4a">Back to Backbone</a></p></body>`;

export default async function handler(req, res) {
  const id = String(req.query.id || '');
  const token = String(req.query.t || '');
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  if (!/^[0-9a-f]{32}$/.test(id) || !/^[0-9a-f]{32}$/.test(token)) return res.status(400).send(page('That link is incomplete.'));
  const path = `reminders/${id}.json`;
  try {
    const r = await get(path, { access: 'private', useCache: false });
    if (!r || r.statusCode !== 200) return res.status(200).send(page("You're already unsubscribed."));
    const rec = JSON.parse(await new Response(r.stream).text());
    if (rec.token !== token) return res.status(400).send(page('That link has expired. Reply to any reminder and we\'ll remove you by hand.'));
    await del(path);
  } catch (e) {
    console.error('unsubscribe failed', e && e.message);
    return res.status(500).send(page('Something went wrong. Reply to any reminder email and we\'ll remove you.'));
  }
  return res.status(200).send(page("Done. You won't get any more vest reminders."));
}
