// International Code of Signals letter flags, drawn as SVG on a 30x20 field (hoist on the left).
// Each agent flies the flag of its first letter; the human flies Papa, the Blue Peter.

const R = '#d4232e', Y = '#ffc20e', B = '#1b45a8', K = '#121318', W = '#ffffff';
const NS = 'http://www.w3.org/2000/svg';

export const NAMES = {
  a: 'Alfa', b: 'Bravo', c: 'Charlie', d: 'Delta', e: 'Echo', f: 'Foxtrot', g: 'Golf', h: 'Hotel', i: 'India',
  j: 'Juliett', k: 'Kilo', l: 'Lima', m: 'Mike', n: 'November', o: 'Oscar', p: 'Papa', q: 'Quebec', r: 'Romeo',
  s: 'Sierra', t: 'Tango', u: 'Uniform', v: 'Victor', w: 'Whiskey', x: 'X-ray', y: 'Yankee', z: 'Zulu',
};

// Shapes per letter: [tag, attrs]. Rectangular flags are clipped by the SVG viewport itself.
const rect = (x, y, w, h, fill) => ['rect', { x, y, width: w, height: h, fill }];
const poly = (points, fill) => ['polygon', { points, fill }];
const bar = (x1, y1, x2, y2, stroke, width = 4) => ['line', { x1, y1, x2, y2, stroke, 'stroke-width': width }];
const SWALLOW = '0,0 30,0 22,10 30,20 0,20';

const yankee = () => {
  const bands = [rect(0, 0, 30, 20, Y)];
  for (let i = 1; i < 10; i += 2) { // ten bends sinister, yellow and red
    const a = i * 6, b = a + 6;
    bands.push(poly(`${a + 1.5},-1 ${b + 1.5},-1 ${b - 31.5},21 ${a - 31.5},21`, R));
  }
  return bands;
};

const DESIGNS = {
  a: [rect(0, 0, 15, 20, W), poly('15,0 30,0 22,10 30,20 15,20', B)],
  b: [poly(SWALLOW, R)],
  c: [rect(0, 0, 30, 20, B), rect(0, 4, 30, 12, W), rect(0, 8, 30, 4, R)],
  d: [rect(0, 0, 30, 20, Y), rect(0, 5, 30, 10, B)],
  e: [rect(0, 0, 30, 10, B), rect(0, 10, 30, 10, R)],
  f: [rect(0, 0, 30, 20, W), poly('15,0 30,10 15,20 0,10', R)],
  g: [0, 1, 2, 3, 4, 5].map((i) => rect(i * 5, 0, 5, 20, i % 2 ? B : Y)),
  h: [rect(0, 0, 15, 20, W), rect(15, 0, 15, 20, R)],
  i: [rect(0, 0, 30, 20, Y), ['circle', { cx: 15, cy: 10, r: 5, fill: K }]],
  j: [rect(0, 0, 30, 20, B), rect(0, 6.67, 30, 6.67, W)],
  k: [rect(0, 0, 15, 20, Y), rect(15, 0, 15, 20, B)],
  l: [rect(0, 0, 15, 10, Y), rect(15, 0, 15, 10, K), rect(0, 10, 15, 10, K), rect(15, 10, 15, 10, Y)],
  m: [rect(0, 0, 30, 20, B), bar(0, 0, 30, 20, W), bar(30, 0, 0, 20, W)],
  n: [...Array(16)].map((_, i) => rect((i % 4) * 7.5, Math.floor(i / 4) * 5, 7.5, 5, (i % 4 + Math.floor(i / 4)) % 2 ? W : B)),
  o: [poly('0,0 0,20 30,20', Y), poly('0,0 30,0 30,20', R)],
  p: [rect(0, 0, 30, 20, B), rect(9, 6, 12, 8, W)],
  q: [rect(0, 0, 30, 20, Y)],
  r: [rect(0, 0, 30, 20, R), rect(12.5, 0, 5, 20, Y), rect(0, 7.5, 30, 5, Y)],
  s: [rect(0, 0, 30, 20, W), rect(9, 6, 12, 8, B)],
  t: [rect(0, 0, 10, 20, R), rect(10, 0, 10, 20, W), rect(20, 0, 10, 20, B)],
  u: [rect(0, 0, 15, 10, R), rect(15, 0, 15, 10, W), rect(0, 10, 15, 10, W), rect(15, 10, 15, 10, R)],
  v: [rect(0, 0, 30, 20, W), bar(0, 0, 30, 20, R), bar(30, 0, 0, 20, R)],
  w: [rect(0, 0, 30, 20, B), rect(6, 4, 18, 12, W), rect(9, 6, 12, 8, R)],
  x: [rect(0, 0, 30, 20, W), rect(12.5, 0, 5, 20, B), rect(0, 7.5, 30, 5, B)],
  y: yankee(),
  z: [poly('0,0 30,0 15,10', Y), poly('0,0 15,10 0,20', K), poly('0,20 15,10 30,20', R), poly('30,0 30,20 15,10', B)],
};

function el(tag, attrs) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

/** The letter flag an agent id flies: its first letter; digits borrow Alfa to Juliett. */
export function letterFor(id) {
  if (id === 'owner') return 'p';
  const c = (id || '?')[0].toLowerCase();
  if (c >= 'a' && c <= 'z') return c;
  if (c >= '0' && c <= '9') return 'abcdefghij'[Number(c)];
  return '?';
}

/** An <svg> flag `h` pixels tall. `letter` is a-z or '?' (an empty, dashed flag). */
export function flag(letter, { h = 20, title, className = '' } = {}) {
  const svg = el('svg', { viewBox: '0 0 30 20', width: h * 1.5, height: h, class: `flag shrink-0 ${className}`, role: 'img', 'aria-label': title || NAMES[letter] || 'No flag' });
  if (title) svg.append(Object.assign(el('title', {}), { textContent: title }));
  const shapes = DESIGNS[letter];
  if (!shapes) {
    svg.append(el('rect', { x: 0.75, y: 0.75, width: 28.5, height: 18.5, fill: 'none', stroke: 'currentColor', 'stroke-opacity': 0.45, 'stroke-width': 1.2, 'stroke-dasharray': '3 2' }));
    return svg;
  }
  for (const [tag, attrs] of shapes) svg.append(el(tag, attrs));
  // A hairline edge so white flags still read on a white page; currentColor keeps it right in dark mode.
  const edge = letter === 'a' || letter === 'b' ? ['polygon', { points: SWALLOW }] : ['rect', { x: 0.25, y: 0.25, width: 29.5, height: 19.5 }];
  svg.append(el(edge[0], { ...edge[1], fill: 'none', stroke: 'currentColor', 'stroke-opacity': 0.22, 'stroke-width': 0.5 }));
  return svg;
}

/** An agent's flag, with its id and flag name as the tooltip. */
export function agentFlag(id, h = 20) {
  if (id === '?' || !id) return flag('?', { h, title: 'Unassigned' });
  const letter = letterFor(id);
  return flag(letter, { h, title: id === 'owner' ? 'You, flying Papa (the Blue Peter)' : `${id}, flying ${NAMES[letter] || 'no flag'}` });
}

export const svgEl = el;
