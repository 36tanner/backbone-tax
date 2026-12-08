// GET /api/cron-reminders  Run daily by Vercel Cron. Emails anyone with a vest in the next 7 days.
// Vercel sends "Authorization: Bearer $CRON_SECRET" when CRON_SECRET is set on the project.
import { list, get, put } from '@vercel/blob';
import { SITE, escHtml, sendEmail } from './_lib/common.mjs';
import { setAside } from './_lib/reminder-math.mjs';
import SITE_CONFIG from '../config.js';
import Offers from '../offers.js';

const usd = (x) => '$' + Math.round(x).toLocaleString('en-US');
const STATE_NAMES = { CA: 'California', NY: 'New York', NYC: 'New York + NYC', NJ: 'New Jersey', MA: 'Massachusetts', IL: 'Illinois' };

export default async function handler(req, res) {
  const secret = process.env.CRON_SECRET;
  if (!secret || req.headers.authorization !== `Bearer ${secret}`) return res.status(401).json({ ok: false });
  if (!process.env.RESEND_API_KEY) return res.status(200).json({ ok: true, skipped: 'RESEND_API_KEY not set' });

  const today = new Date();
  const horizon = new Date(today.getTime() + 7 * 86400000).toISOString().slice(0, 10);
  const todayStr = today.toISOString().slice(0, 10);
  let cursor, sent = 0, checked = 0;
  do {
    const page = await list({ prefix: 'reminders/', cursor, limit: 1000 });
    cursor = page.hasMore ? page.cursor : undefined;
    for (const b of page.blobs) {
      checked++;
      try {
        const r = await get(b.pathname, { access: 'private', useCache: false });
        if (!r || r.statusCode !== 200) continue;
        const rec = JSON.parse(await new Response(r.stream).text());
        if (rec.confirmed === false) continue; // double opt-in: never email an unconfirmed address
        const due = rec.vests.filter((v) => !v.sent && v.date >= todayStr && v.date <= horizon);
        if (!due.length) continue;
        const id = b.pathname.slice('reminders/'.length, -'.json'.length);
        const unsub = `${SITE}/api/unsubscribe?id=${id}&t=${rec.token}`;
        for (const v of due) {
          const s = setAside(rec, v);
          const when = new Date(v.date + 'T12:00:00Z').toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric', timeZone: 'UTC' });
          const stateLine = rec.state && rec.state !== 'none' ? ` plus ${Math.round(s.stateMarginal * 1000) / 10}% ${STATE_NAMES[rec.state] || ''}` : '';
          const ok = await sendEmail({
            to: rec.email,
            subject: `RSUs vest ${when}: set aside about ${usd(s.amount)}`,
            text: `Your ${usd(v.value)} vest on ${when} will be withheld at 22% federal. At your ${Math.round(s.fedMarginal * 100)}% bracket${stateLine}, that leaves about ${usd(s.amount)} unpaid.\n\nOptions:\n- Move ${usd(s.amount)} to savings when the shares land, for April.\n- Or raise your withholding: ${SITE}/w4\n\nShare price changed a lot? Update your schedule: ${SITE}/reminders\n\n${[Offers.savingsText(SITE_CONFIG, s.amount), Offers.sponsorText(SITE_CONFIG)].filter(Boolean).map((x) => x + '\n\n').join('')}Stop these emails: ${unsub}`,
            html: `<p>Your <b>${usd(v.value)}</b> vest on <b>${escHtml(when)}</b> will be withheld at 22% federal. At your ${Math.round(s.fedMarginal * 100)}% bracket${escHtml(stateLine)}, that leaves about <b>${usd(s.amount)}</b> unpaid.</p>` +
              `<p><b>Options</b></p><ul><li>Move ${usd(s.amount)} to savings when the shares land, for April.</li><li>Or raise your withholding with the <a href="${SITE}/w4">2027 W-4 planner</a>.</li></ul>` +
              `<p>Share price changed a lot? <a href="${SITE}/reminders">Update your schedule</a>.</p>` +
              Offers.savingsHtml(SITE_CONFIG, s.amount) + Offers.sponsorHtml(SITE_CONFIG) +
              `<p style="color:#6b717b;font-size:13px"><a href="${unsub}">Stop these emails</a></p>`,
          });
          if (ok) { v.sent = true; sent++; }
        }
        await put(b.pathname, JSON.stringify(rec), { access: 'private', contentType: 'application/json', addRandomSuffix: false, allowOverwrite: true });
      } catch (e) {
        console.error('reminder failed', b.pathname, e && e.message);
      }
    }
  } while (cursor);
  return res.status(200).json({ ok: true, checked, sent });
}
