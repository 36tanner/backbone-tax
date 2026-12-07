// Pay-stub reader: turns positioned text from a digital PDF into year-end-check inputs.
// Pure functions, no DOM. Works in browser (window.StubParse) and Node.
//
// Input: lines = [{ y, items: [{ str, x }] }] in reading order (top to bottom, left to right).
// Strategy: find the column headers ("Current" / "This Period" and "YTD" / "Year to Date") to know
// which x-position holds each column, then read amounts from labelled rows. When no header is
// found, the last amount on a row is taken as YTD and the one before it as the current period.
(function (root) {
  'use strict';

  const AMOUNT = /^\(?-?\$?\d{1,3}(?:,\d{3})*(?:\.\d{2})?\)?$|^\(?-?\$?\d+\.\d{2}\)?$/;

  function toAmount(s) {
    const t = String(s).trim();
    if (!AMOUNT.test(t)) return null;
    const neg = t.startsWith('(') || t.includes('-');
    const n = parseFloat(t.replace(/[^0-9.]/g, ''));
    return Number.isFinite(n) ? (neg ? -n : n) : null;
  }

  // Merge pdf.js text items into lines. Items within `tol` points vertically share a line.
  function groupLines(items, tol = 3) {
    const sorted = items.filter((i) => i.str && i.str.trim()).slice().sort((a, b) => b.y - a.y || a.x - b.x);
    const lines = [];
    for (const it of sorted) {
      const line = lines.find((l) => Math.abs(l.y - it.y) <= tol);
      if (line) line.items.push(it);
      else lines.push({ y: it.y, items: [it] });
    }
    for (const l of lines) l.items.sort((a, b) => a.x - b.x);
    return lines.sort((a, b) => b.y - a.y);
  }

  const lineText = (l) => l.items.map((i) => i.str).join(' ').replace(/\s+/g, ' ').trim();

  function amountsOn(line) {
    const out = [];
    for (const it of line.items) {
      // An item can hold several tokens ("1,234.56 45,678.90"); split and spread them across its width.
      const parts = it.str.trim().split(/\s+/);
      parts.forEach((p, k) => {
        const v = toAmount(p);
        if (v !== null) out.push({ v, x: it.x + (it.w ? (it.w * k) / parts.length : k * 40) });
      });
    }
    return out;
  }

  function findColumns(lines) {
    for (const l of lines) {
      let cur = null, ytd = null;
      for (const it of l.items) {
        const s = it.str.trim().toLowerCase();
        if (/^(ytd|y-t-d|year to date|year-to-date|ytd amount|ytd total)$/.test(s)) ytd = it.x;
        else if (/^(current|this period|current period|current amount|period)$/.test(s)) cur = it.x;
      }
      if (ytd !== null) return { cur, ytd };
    }
    return null;
  }

  function pick(amounts, cols) {
    if (!amounts.length) return { current: null, ytd: null };
    if (cols) {
      const near = (x) => amounts.reduce((best, a) => (Math.abs(a.x - x) < Math.abs(best.x - x) ? a : best));
      const ytd = near(cols.ytd);
      const current = cols.cur !== null ? near(cols.cur) : null;
      return { ytd: ytd.v, current: current && current !== ytd ? current.v : null };
    }
    return {
      ytd: amounts[amounts.length - 1].v,
      current: amounts.length > 1 ? amounts[amounts.length - 2].v : null,
    };
  }

  // Row matchers. Order matters: more specific patterns first. `not` excludes look-alike rows.
  const ROWS = {
    fedTaxable: { re: /(federal|fed|fit|fwt)\.?\s*(taxable|tax\s*able)(\s*(wages|gross|earnings|income))?|taxable\s*wages?\s*[-–(]?\s*(federal|fed)/i },
    fedTax: { re: /federal\s*(income\s*)?(tax|withholding)|fed(eral)?\s*inc(ome)?\.?\s*tax|\bfed(eral)?\.?\s*(withholding|w\/?h|wh|tax)\b|\bfitw?\b|\bfwt\b/i, not: /taxable|medicare|social|oasdi|fica/i },
    stateTax: { re: /\b(ca|ny|nys|nj|ma|il|state)\b[^a-z]{0,3}(income\s*)?(tax|withholding|w\/?h|wh)\b|\bsit(w)?\b|california\s*(state\s*)?(income\s*)?tax|(new\s*york|new\s*jersey|massachusetts|illinois)\s*(state\s*)?(income\s*)?tax/i, not: /taxable|sdi|disability|unemploy|sui|pfl|family\s*leave|city|local|nyc/i },
    cityTax: { re: /\b(nyc|new\s*york\s*city|city)\b.*\b(tax|withholding|w\/?h|wh)\b/i, not: /taxable/i },
    rsu: { re: /\b(rsu|gsu|psu|restricted\s*stock|stock\s*(award|vest|units?|income|comp))/i, not: /offset|refund|tax/i },
    bonus: { re: /\bbonus\b/i, not: /offset|tax/i },
    gross: { re: /^(total\s*)?gross(\s*(pay|earnings|wages))?\b/i, not: /taxable|net/i },
  };

  function findDate(text) {
    const m = text.match(/\b(\d{4})-(\d{2})-(\d{2})\b/) || text.match(/\b(\d{1,2})[\/-](\d{1,2})[\/-](\d{2,4})\b/);
    if (!m) return null;
    let y, mo, d;
    if (m[1].length === 4) { y = +m[1]; mo = +m[2]; d = +m[3]; } else { mo = +m[1]; d = +m[2]; y = +m[3]; if (y < 100) y += 2000; }
    if (mo < 1 || mo > 12 || d < 1 || d > 31) return null;
    return `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
  }

  function findFrequency(text) {
    const t = text.toLowerCase();
    if (/semi-?\s?monthly/.test(t)) return 'semimonthly';
    if (/bi-?\s?weekly/.test(t)) return 'biweekly';
    if (/\bweekly\b/.test(t)) return 'weekly';
    if (/\bmonthly\b/.test(t)) return 'monthly';
    return null;
  }

  // Remaining paychecks after `payDate` in its calendar year.
  function paychecksLeft(payDate, frequency) {
    if (!payDate || !frequency) return null;
    const d = new Date(payDate + 'T00:00:00Z');
    if (Number.isNaN(d.getTime())) return null;
    const end = Date.UTC(d.getUTCFullYear(), 11, 31);
    const days = Math.floor((end - d.getTime()) / 86400000);
    if (frequency === 'weekly') return Math.floor(days / 7);
    if (frequency === 'biweekly') return Math.floor(days / 14);
    const monthsLeft = 11 - d.getUTCMonth();
    if (frequency === 'monthly') return monthsLeft;
    if (frequency === 'semimonthly') return monthsLeft * 2 + (d.getUTCDate() < 15 ? 1 : 0);
    return null;
  }

  function parse(lines) {
    const cols = findColumns(lines);
    const all = lines.map(lineText).join('\n');
    const found = {};

    for (const line of lines) {
      const text = lineText(line);
      for (const [key, rule] of Object.entries(ROWS)) {
        if (found[key]) continue;
        if (!rule.re.test(text) || (rule.not && rule.not.test(text))) continue;
        const amounts = amountsOn(line);
        if (!amounts.length) continue;
        found[key] = { ...pick(amounts, cols), label: text };
        break; // one meaning per row
      }
    }

    let payDate = null;
    for (const line of lines) {
      const t = lineText(line);
      const m = t.match(/(pay|check|advice)\s*date\s*:?\s*(.*)$/i);
      if (m) { payDate = findDate(m[2]); if (payDate) break; }
    }
    const frequency = findFrequency(all);

    const state = /\bNYC\b|New York City/i.test(all) && found.cityTax ? 'NYC'
      : /\b(CA|California)\b/.test(all) && found.stateTax ? 'CA'
      : /\b(NY|NYS|New York)\b/.test(all) && found.stateTax ? 'NY'
      : /\b(NJ|New Jersey)\b/.test(all) && found.stateTax ? 'NJ'
      : /\b(MA|Massachusetts)\b/.test(all) && found.stateTax ? 'MA'
      : /\b(IL|Illinois)\b/.test(all) && found.stateTax ? 'IL' : null;

    const stateYtd = found.stateTax ? found.stateTax.ytd + (state === 'NYC' && found.cityTax ? found.cityTax.ytd : 0) : null;
    const stateCur = found.stateTax && found.stateTax.current !== null
      ? found.stateTax.current + (state === 'NYC' && found.cityTax && found.cityTax.current !== null ? found.cityTax.current : 0) : null;
    const supplemental = (found.rsu ? found.rsu.ytd : 0) + (found.bonus ? found.bonus.ytd : 0);

    const result = {
      ytdWages: found.fedTaxable ? found.fedTaxable.ytd : null,
      ytdFedWithheld: found.fedTax ? Math.abs(found.fedTax.ytd) : null,
      ytdStateWithheld: stateYtd !== null ? Math.abs(stateYtd) : null,
      ytdSupplemental: supplemental > 0 ? supplemental : null,
      wagePerCheck: found.fedTaxable ? found.fedTaxable.current : null,
      fedPerCheck: found.fedTax && found.fedTax.current !== null ? Math.abs(found.fedTax.current) : null,
      statePerCheck: stateCur !== null ? Math.abs(stateCur) : null,
      payDate,
      frequency,
      paychecksLeft: paychecksLeft(payDate, frequency),
      state,
      grossYtd: found.gross ? found.gross.ytd : null,
      columnsDetected: !!cols,
    };
    // Per-check values are only trustworthy as "regular" pay if no RSU vested this period.
    if (found.rsu && found.rsu.current) result.perCheckIncludesRsu = true;
    return result;
  }

  // OCR adapter: Tesseract words (top-down pixel boxes) -> the same line structure pdf.js produces.
  // OCR often confuses letters and digits inside amounts; repair tokens that are clearly numbers.
  function repairOcrToken(t) {
    const s = t.replace(/[—–]/g, '-');
    if (!/^[\$(\-]?[\dOoSsIl|,.]+\)?$/.test(s)) return t;
    if ((s.match(/\d/g) || []).length < 2) return t;
    return s.replace(/[Oo]/g, '0').replace(/[Ss]/g, '5').replace(/[Il|]/g, '1');
  }

  function fromOcrWords(words) {
    const items = words
      .filter((w) => w.text && w.text.trim())
      .map((w) => ({ str: repairOcrToken(w.text.trim()), x: w.bbox.x0, y: -(w.bbox.y0 + w.bbox.y1) / 2, w: w.bbox.x1 - w.bbox.x0, h: w.bbox.y1 - w.bbox.y0 }));
    if (!items.length) return [];
    const heights = items.map((i) => i.h).sort((a, b) => a - b);
    const median = heights[Math.floor(heights.length / 2)];
    return groupLines(items, Math.max(4, median * 0.6));
  }

  function wordsFromBlocks(blocks) {
    const out = [];
    for (const b of blocks || []) for (const p of b.paragraphs || []) for (const l of p.lines || []) for (const w of l.words || []) out.push(w);
    return out;
  }

  const api = { parse, groupLines, toAmount, paychecksLeft, findDate, fromOcrWords, wordsFromBlocks, repairOcrToken };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.StubParse = api;
})(typeof self !== 'undefined' ? self : this);
