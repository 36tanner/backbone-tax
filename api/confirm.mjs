// GET /api/confirm?id=...&t=...  Confirms a vest-reminder signup (double opt-in).
import { get, put } from '@vercel/blob';

const page = (msg) => `<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><title>Backbone</title>
<body style="font:16px/1.5 system-ui,sans-serif;max-width:480px;margin:80px auto;padding:0 16px;color:#15171a;background:#fafaf7">
<p>${msg}</p><p><a href="/" style="color:#004225">Back to Backbone</a></p></body>`;

export default async function handler(req, res) {
  const id = String(req.query.id || '');
  const token = String(req.query.t || '');
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  if (!/^[0-9a-f]{32}$/.test(id) || !/^[0-9a-f]{32}$/.test(token)) return res.status(400).send(page('That link is incomplete.'));
  const path = `reminders/${id}.json`;
  try {
    const r = await get(path, { access: 'private', useCache: false });
    if (!r || r.statusCode !== 200) return res.status(404).send(page('That signup has expired. Set up reminders again at usebackbone.one/reminders.'));
    const rec = JSON.parse(await new Response(r.stream).text());
    if (rec.confirmed) return res.status(200).send(page("You're already confirmed. Reminders will arrive a week before each vest."));
    if (rec.confirmToken !== token) return res.status(400).send(page('That link has expired. Set up reminders again at usebackbone.one/reminders.'));
    rec.confirmed = true;
    rec.confirmedAt = new Date().toISOString();
    await put(path, JSON.stringify(rec), { access: 'private', contentType: 'application/json', addRandomSuffix: false, allowOverwrite: true });
  } catch (e) {
    console.error('confirm failed', e && e.message);
    return res.status(500).send(page('Something went wrong. Try the link again in a minute.'));
  }
  return res.status(200).send(page("Confirmed. You'll get an email a week before each vest, with the amount to set aside."));
}
