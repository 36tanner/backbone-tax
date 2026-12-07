// Counts for the report demand test, read from the Blob store.
// Used by scripts/report-stats.mjs (run by hand) and the weekly digest.
import { list, get } from '@vercel/blob';

export async function listAll(prefix) {
  const out = [];
  let cursor;
  do {
    const page = await list({ prefix, cursor, limit: 1000 });
    out.push(...page.blobs);
    cursor = page.hasMore ? page.cursor : undefined;
  } while (cursor);
  return out;
}

export async function readJson(pathname) {
  try {
    const r = await get(pathname, { access: 'private', useCache: false });
    if (!r || r.statusCode !== 200) return null;
    return JSON.parse(await new Response(r.stream).text());
  } catch { return null; }
}

const countBy = (items, key) => {
  const m = {};
  for (const x of items) { const k = (x && x[key]) || 'unknown'; m[k] = (m[k] || 0) + 1; }
  return Object.fromEntries(Object.entries(m).sort((a, b) => b[1] - a[1]));
};

// sinceMs: only count records stored at or after this time (default: all time).
export async function reportStats({ sinceMs = 0 } = {}) {
  const keep = (b) => new Date(b.uploadedAt).getTime() >= sinceMs;
  const [clickBlobs, signupBlobs] = await Promise.all([listAll('events/report_click/'), listAll('signups/')]);
  const clicks = (await Promise.all(clickBlobs.filter(keep).map((b) => readJson(b.pathname)))).filter(Boolean);
  const signups = (await Promise.all(signupBlobs.filter(keep).map((b) => readJson(b.pathname)))).filter(Boolean);
  // Report emails are stored as signups with a source starting "report" (older ones: "report-<range>").
  const reportEmails = signups.filter((s) => String(s.source || '').startsWith('report'));
  return {
    totalClicks: clicks.length,
    clicksByPage: countBy(clicks, 'page'),
    clicksBySource: countBy(clicks, 'source'),
    emailsCollected: reportEmails.length,
    uniqueEmails: new Set(reportEmails.map((s) => s.email)).size,
  };
}
