// Report demand-test counts. Read-only.
//
//   vercel env pull .env.local                       # once, to get BLOB_READ_WRITE_TOKEN
//   node --env-file=.env.local scripts/report-stats.mjs          # all time
//   node --env-file=.env.local scripts/report-stats.mjs --days 7 # last 7 days
import { reportStats } from '../api/_lib/report-stats.mjs';

if (!process.env.BLOB_READ_WRITE_TOKEN) {
  console.error('BLOB_READ_WRITE_TOKEN is not set. Run: vercel env pull .env.local, then node --env-file=.env.local scripts/report-stats.mjs');
  process.exit(1);
}
const i = process.argv.indexOf('--days');
const days = i > -1 ? Number(process.argv[i + 1]) : 0;
const s = await reportStats({ sinceMs: days > 0 ? Date.now() - days * 86400000 : 0 });

const table = (obj) => Object.entries(obj).map(([k, v]) => `    ${String(v).padStart(5)}  ${k}`).join('\n') || '        —';
console.log(`Report demand test, ${days > 0 ? `last ${days} days` : 'all time'}`);
console.log(`  Total report clicks: ${s.totalClicks}`);
console.log(`  Clicks by page:\n${table(s.clicksByPage)}`);
console.log(`  Clicks by source:\n${table(s.clicksBySource)}`);
console.log(`  Emails collected: ${s.emailsCollected} (${s.uniqueEmails} unique)`);
