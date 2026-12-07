// What to set aside for one vest, using the same engine as the site. The year's total shortfall
// (exact bracket math across all of that year's vests) is split across vests by value.
import TrueUp from '../../tax.js';

export function setAside(rec, vest) {
  const year = String(vest.date).slice(0, 4);
  const sameYear = rec.vests.filter((v) => String(v.date).startsWith(year));
  const rsu = sameYear.reduce((a, v) => a + (+v.value || 0), 0);
  const s = TrueUp.rsuShortfall({ year: year === '2027' ? 2027 : 2026, status: rec.status, state: rec.state, salary: +rec.salary || 0, rsu });
  const amount = rsu > 0 ? s.total * ((+vest.value || 0) / rsu) : 0;
  return { amount, fedMarginal: s.fedMarginal, stateMarginal: s.stateMarginal };
}
