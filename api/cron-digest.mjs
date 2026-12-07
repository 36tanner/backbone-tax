// GET /api/cron-digest  Weekly business digest, run Mondays by Vercel Cron.
// Counts what was stored in the last 7 days (signups, report interest, reminders, CPA leads, pro
// applications) and emails it to the owner. Same CRON_SECRET auth as the reminder cron.
import { list, get } from '@vercel/blob';
import { OWNER_EMAIL, escHtml, sendEmail } from './_lib/common.mjs';
import { reportStats } from './_lib/report-stats.mjs';

const DAY = 86400000;

async function blobs(prefix) {
  const out = [];
  let cursor;
  do {
    const page = await list({ prefix, cursor, limit: 1000 });
    out.push(...page.blobs);
    cursor = page.hasMore ? page.cursor : undefined;
  } while (cursor);
  return out;
}

async function readJson(pathname) {
  try {
    const r = await get(pathname, { access: 'private', useCache: false });
    if (!r || r.statusCode !== 200) return null;
    return JSON.parse(await new Response(r.stream).text());
  } catch { return null; }
}

const tally = (items, key) => items.reduce((m, x) => { const k = (x && x[key]) || 'none'; m[k] = (m[k] || 0) + 1; return m; }, {});
const fmtTally = (t) => Object.entries(t).sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${v}`).join(', ') || '—';

export async function buildDigest(now = new Date()) {
  const since = now.getTime() - 7 * DAY;
  const recent = (arr) => arr.filter((b) => new Date(b.uploadedAt).getTime() >= since);

  const [signups, clicks, reminders, clients, pros] = await Promise.all([
    blobs('signups/'), blobs('events/report_click/'),
    blobs('reminders/'), blobs('leads/client/'), blobs('leads/pro/'),
  ]);

  const newSignups = await Promise.all(recent(signups).map((b) => readJson(b.pathname)));
  const week = await reportStats({ sinceMs: since });
  const newClients = (await Promise.all(recent(clients).map((b) => readJson(b.pathname)))).filter(Boolean);
  const newPros = (await Promise.all(recent(pros).map((b) => readJson(b.pathname)))).filter(Boolean);

  return {
    weekEnding: now.toISOString().slice(0, 10),
    rows: [
      ['Email signups', recent(signups).length, signups.length, 'by source: ' + fmtTally(tally(newSignups, 'source'))],
      ['Report button clicks', recent(clicks).length, clicks.length, 'by page: ' + fmtTally(week.clicksByPage) + '; by source: ' + fmtTally(week.clicksBySource)],
      ['Report emails left', week.emailsCollected, null, 'optional after a click'],
      ['Vest reminder signups', recent(reminders).length, reminders.length, 'includes updated schedules'],
      ['CPA match requests', newClients.length, clients.length, ''],
      ['Tax pro applications', newPros.length, pros.length, ''],
    ],
    clients: newClients,
    pros: newPros,
  };
}

function render(d) {
  const table = d.rows.map(([k, week, total, note]) =>
    `<tr><td style="padding:4px 12px 4px 0">${escHtml(k)}</td><td style="padding:4px 12px;text-align:right"><b>${week}</b></td><td style="padding:4px 12px;text-align:right;color:#6b717b">${total === null ? '' : total}</td><td style="padding:4px 0;color:#6b717b;font-size:13px">${escHtml(note)}</td></tr>`).join('');
  const people = (arr, fields) => arr.length
    ? '<ul>' + arr.map((x) => `<li>${fields.map((f) => escHtml(x[f] || '')).filter(Boolean).join(' · ')}</li>`).join('') + '</ul>'
    : '<p style="color:#6b717b">None this week.</p>';
  const clicks = d.rows[1][2];
  const nudge = clicks >= 30
    ? '<p><b>Report clicks have passed 30.</b> Payments stay off until you decide (PAYMENTS_ENABLED in site/assets/config.js).</p>' : '';
  const html = `<div style="font:15px/1.5 system-ui,sans-serif;color:#15171a;max-width:640px">` +
    `<h2 style="margin:0 0 4px">Backbone weekly digest</h2><p style="margin:0 0 16px;color:#6b717b">Week ending ${d.weekEnding}</p>` +
    `<table style="border-collapse:collapse"><tr><th style="text-align:left;padding:4px 12px 4px 0">Metric</th><th style="padding:4px 12px">This week</th><th style="padding:4px 12px">All time</th><th></th></tr>${table}</table>` +
    nudge +
    `<h3>New CPA match requests</h3>${people(d.clients, ['name', 'email', 'state', 'income', 'situation'])}` +
    `<h3>New tax pro applications</h3>${people(d.pros, ['name', 'email', 'firm', 'credential', 'states'])}` +
    `<p style="color:#6b717b;font-size:13px">Traffic and sources: Vercel dashboard → usebackbone → Analytics. Fill the weekly scorecard in the marketing doc.</p></div>`;
  const text = `Backbone weekly digest, week ending ${d.weekEnding}\n\n` +
    d.rows.map(([k, w, t, n]) => `${k}: ${w} this week${t === null ? '' : ` (${t} all time)`}${n ? ' — ' + n : ''}`).join('\n') +
    (clicks >= 30 ? '\n\nReport clicks have passed 30. Payments stay off until you decide (PAYMENTS_ENABLED).' : '') +
    `\n\nNew CPA requests: ${d.clients.length}\nNew pro applications: ${d.pros.length}\n\nTraffic: Vercel dashboard → Analytics.`;
  return { html, text };
}

export default async function handler(req, res) {
  const secret = process.env.CRON_SECRET;
  if (!secret || req.headers.authorization !== `Bearer ${secret}`) return res.status(401).json({ ok: false });
  try {
    const d = await buildDigest();
    const { html, text } = render(d);
    const sent = await sendEmail({
      to: process.env.NOTIFY_EMAIL || OWNER_EMAIL,
      subject: `Backbone this week: ${d.rows[0][1]} signups, ${d.rows[1][1]} report clicks, ${d.rows[4][1]} CPA requests`,
      html, text,
    });
    return res.status(200).json({ ok: true, sent, rows: d.rows });
  } catch (e) {
    console.error('digest failed', e && e.message);
    return res.status(500).json({ ok: false });
  }
}
