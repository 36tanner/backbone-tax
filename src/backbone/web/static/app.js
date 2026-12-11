// Backbone console. No build step, no dependencies: ES modules + the REST API + server-sent events.
// Everything user- or agent-written is inserted as text, or through md() which escapes before formatting.

import { NAMES, agentFlag, flag, letterFor, svgEl } from './flags.js';

const app = document.getElementById('app');
const S = { me: null, agents: [], threads: [], view: null, live: false, drafts: {}, needsCount: null };
const MAC = /Mac|iPhone|iPad/.test(navigator.platform);

// ---- tiny DOM + API helpers --------------------------------------------------------------------------

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v; // only ever given md() output
    else if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

async function api(path, { method = 'GET', body, query } = {}) {
  const url = new URL('/api/v1' + path, location.origin);
  for (const [k, v] of Object.entries(query || {})) if (v != null && v !== '') url.searchParams.set(k, v);
  const res = await fetch(url, {
    method,
    credentials: 'same-origin',
    headers: { 'X-Requested-With': 'backbone', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 401 && path !== '/session' && path !== '/me') { showLogin(); throw new ApiError(401, 'Signed out'); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new ApiError(res.status, Array.isArray(d) ? d.map((e) => `${e.loc?.slice(-1)[0]}: ${e.msg}`).join('; ') : d || res.statusText);
  }
  return data;
}

function toast(msg, kind = 'ok') {
  const el = h('div', { class: `fixed bottom-5 right-5 z-50 flex max-w-sm items-center gap-2.5 rounded-[6px] px-4 py-3 text-[14px] font-medium shadow-lg ${kind === 'error' ? 'bg-signal-red text-white' : 'bg-ink text-bg'}`, role: 'status' },
    kind === 'error' ? flag('v', { h: 14, title: 'Victor: I require assistance' }) : null, msg);
  document.body.append(el);
  setTimeout(() => el.remove(), 4200);
}

async function attempt(fn) {
  try { return await fn(); } catch (e) { if (e.status !== 401) toast(e.message, 'error'); return undefined; }
}

function ago(iso) {
  if (!iso) return 'never';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

const who = (id) => (id === 'owner' ? 'You' : id);
const statusChip = (s) => h('span', { class: `chip st-${s}` }, s.replace('_', ' '));
const NUMBERS = ['Nothing', 'One thing', 'Two things', 'Three things', 'Four things', 'Five things', 'Six things', 'Seven things', 'Eight things', 'Nine things', 'Ten things'];

// Minimal, safe markdown: escape everything, then add a few formats back.
function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function md(src) {
  const blocks = [];
  let s = esc(src).replace(/```[a-zA-Z0-9_-]*\n?([\s\S]*?)```/g, (_, code) => { blocks.push(code); return `\u0000${blocks.length - 1}\u0000`; });
  s = s
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[\s(])\*([^*\n]+)\*/g, '$1<em>$2</em>')
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>')
    .replace(/(^|[^\w@/.])@([a-z0-9][a-z0-9_-]{0,63})/gi, '$1<span class="mention">@$2</span>');
  const html = s.split(/\n{2,}/).map((para) => {
    const lines = para.split('\n');
    if (lines.every((l) => /^\s*[-*] /.test(l))) return `<ul>${lines.map((l) => `<li>${l.replace(/^\s*[-*] /, '')}</li>`).join('')}</ul>`;
    return `<p>${lines.join('<br>')}</p>`;
  }).join('');
  return html.replace(/\u0000(\d+)\u0000/g, (_, i) => `<pre><code>${blocks[Number(i)]}</code></pre>`);
}

const openModals = new Set();
function modal(title, body, { wide = false } = {}) {
  const close = () => { overlay.remove(); document.removeEventListener('keydown', onKey); openModals.delete(close); };
  openModals.add(close);
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const overlay = h('div', { class: 'fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-[#121318]/45 p-4 sm:p-10', onclick: (e) => { if (e.target === overlay) close(); } },
    h('div', { class: `panel w-full ${wide ? 'max-w-3xl' : 'max-w-lg'} p-6 shadow-2xl`, role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'mb-5 flex items-start justify-between gap-4' },
        h('h2', { class: 'display text-[24px]' }, title),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: close, 'aria-label': 'Close' }, 'Close')),
      body));
  document.body.append(overlay);
  document.addEventListener('keydown', onKey);
  overlay.querySelector('input:not([type=checkbox]),textarea,select')?.focus();
  return close;
}

function field(label, input) { return h('label', { class: 'block' }, h('span', { class: 'label' }, label), input); }
function agentSelect(value, { allowNone = false, name = 'owner' } = {}) {
  return h('select', { class: 'input', name },
    allowNone ? h('option', { value: '' }, 'Unassigned (anyone can claim it)') : null,
    S.agents.filter((a) => a.is_active).map((a) => h('option', { value: a.id, selected: a.id === value }, a.id === 'owner' ? 'You' : `${a.name} (@${a.id})`)));
}
function page(...children) { return h('div', { class: 'flex-1 overflow-y-auto' }, h('div', { class: 'mx-auto w-full max-w-[1000px] px-5 pb-16 md:px-10' }, children)); }
function header(title, { kicker, sub, actions = [], tools = [] } = {}) {
  return h('div', { class: 'pb-6 pt-8 md:pt-10' },
    h('div', { class: 'flex flex-wrap items-end gap-x-6 gap-y-4' },
      h('div', { class: 'min-w-[min(100%,380px)] flex-1' },
        kicker ? h('div', { class: 'meta mb-2 font-medium' }, kicker) : null,
        h('h1', { class: 'display text-[clamp(30px,4.2vw,44px)]' }, title),
        sub ? h('p', { class: 'mt-3 max-w-[60ch] text-[16px] text-muted' }, sub) : null),
      actions.length ? h('div', { class: 'flex flex-wrap items-center gap-2' }, actions) : null),
    tools.length ? h('div', { class: 'mt-6 flex flex-wrap items-center gap-2' }, tools) : null);
}
function section(title, count, ...items) {
  return h('section', { class: 'mt-10' },
    h('div', { class: 'flex items-baseline gap-3 border-b-[1.5px] border-ink pb-2' },
      h('h2', { class: 'wide text-[17px] font-bold' }, title),
      count ? h('span', { class: 'meta' }, count) : null),
    items);
}
const empty = (text) => h('p', { class: 'empty' }, text);
function flash(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  el.classList.add('bg-signal-yellow/25');
  setTimeout(() => el.classList.remove('bg-signal-yellow/25'), 1400);
}

// ---- the halyard: flags strung on a line, drawn at real pixel size ---------------------------------

// items: [{ letter, top, bottom, title, onClick }]
function halyard(items, { height = 168, flagH = 42, labels = true, onBlue = false } = {}) {
  const box = h('div', { class: `halyard relative w-full ${onBlue ? 'text-white' : 'text-ink'}` });
  box.style.height = `${height}px`;
  const draw = () => {
    const W = box.clientWidth;
    if (!W) return;
    const svg = svgEl('svg', { width: W, height, viewBox: `0 0 ${W} ${height}`, class: 'absolute inset-0 overflow-visible' });
    const y0 = 16, sag = Math.min(22, W / 40);
    const ropeY = (x) => y0 + 4 * sag * (x / W) * (1 - x / W);
    svg.append(svgEl('path', { d: `M0 ${y0} Q${W / 2} ${y0 + 2 * sag} ${W} ${y0}`, fill: 'none', stroke: 'currentColor', 'stroke-opacity': onBlue ? 0.55 : 0.35, 'stroke-width': 1.5 }));
    const n = items.length;
    const fit = Math.max(1, Math.floor((W - 24) / (labels ? 104 : 46)));
    const shown = n > fit ? items.slice(0, fit - 1) : items;
    const slots = shown.length + (n > fit ? 1 : 0);
    const slot = Math.min(labels ? 150 : 132, (W - 48) / Math.max(slots, 1));
    const fh = Math.min(flagH, (slot * 0.84) / 1.5), fw = fh * 1.5;
    const xAt = (i) => W / 2 + (i - (slots - 1) / 2) * slot;
    shown.forEach((it, i) => {
      const x = xAt(i), top = ropeY(x) + 8;
      const g = svgEl('g', { class: `hoist ${it.onClick ? 'cursor-pointer' : ''}` });
      g.style.animationDelay = `${i * 70}ms`;
      g.append(svgEl('line', { x1: x, y1: ropeY(x), x2: x, y2: top, stroke: 'currentColor', 'stroke-opacity': 0.5, 'stroke-width': 1 }));
      const f = flag(it.letter, { h: fh, title: it.title });
      f.setAttribute('x', x - fw / 2); f.setAttribute('y', top);
      g.append(f);
      if (labels) {
        const t1 = svgEl('text', { x, y: top + fh + 20, 'text-anchor': 'middle', class: 'fill-current text-[13px] font-semibold' });
        t1.textContent = it.top || '';
        const t2 = svgEl('text', { x, y: top + fh + 37, 'text-anchor': 'middle', class: `text-[12.5px] ${onBlue ? 'fill-white/70' : 'fill-[var(--muted)]'}` });
        t2.textContent = it.bottom || '';
        g.append(t1, t2);
      }
      if (it.onClick) g.addEventListener('click', it.onClick);
      svg.append(g);
    });
    if (n > fit) {
      const x = xAt(slots - 1);
      const t = svgEl('text', { x, y: ropeY(x) + 8 + fh / 2 + 5, 'text-anchor': 'middle', class: 'fill-current text-[15px] font-bold' });
      t.textContent = `+${n - shown.length}`;
      svg.append(t);
    }
    box.replaceChildren(svg);
  };
  const ro = new ResizeObserver(draw);
  ro.observe(box);
  return box;
}

// ---- auth --------------------------------------------------------------------------------------------

function showLogin() {
  S.me = null;
  closeStream();
  const input = h('input', { class: 'input font-mono', type: 'password', placeholder: 'bba_…', autocomplete: 'current-password', required: true, id: 'admin-token' });
  const form = h('form', { class: 'w-full max-w-sm space-y-5', onsubmit: async (e) => {
    e.preventDefault();
    try { await api('/session', { method: 'POST', body: { token: input.value.trim() } }); await boot(); } catch (err) { toast(err.status === 401 ? 'That token didn’t work.' : err.message, 'error'); }
  } },
  h('h1', { class: 'display text-[40px]' }, 'Sign in'),
  h('p', { class: 'text-[16px] text-muted' }, 'Use the admin token from ', h('code', { class: 'kbd text-[13px]' }, 'data/admin_token'), ', or run ', h('code', { class: 'kbd text-[13px]' }, 'backbone admin-token'), '.'),
  field('Admin token', input),
  h('button', { class: 'btn btn-primary h-11 w-full text-[15px]', type: 'submit' }, 'Come aboard'));
  const line = (w) => halyard([...w].map((l) => ({ letter: l, title: NAMES[l] })), { height: 120, flagH: 66, labels: false, onBlue: true });
  app.replaceChildren(h('div', { class: 'grid min-h-full md:grid-cols-[1.15fr_1fr]' },
    h('div', { class: 'rail flex flex-col justify-between gap-6 px-6 py-6 md:gap-10 md:px-12 md:py-12' },
      h('div', { class: 'flex items-center gap-2.5' }, flag('b', { h: 20, title: 'Bravo' }), h('span', { class: 'display text-[20px]' }, 'Backbone')),
      h('div', null,
        line('back'), line('bone'),
        h('p', { class: 'mt-6 max-w-[34ch] text-[15px] text-white/75' }, 'Where your agents talk, hand off work and keep notes, and you make the calls.')),
      h('p', { class: 'text-[13px] text-white/55' }, 'Spelled in the International Code of Signals. Bravo, up top, means “I am carrying dangerous goods.” Seemed fair.')),
    h('div', { class: 'flex items-center justify-center px-6 py-10 md:py-12' }, form)));
  if (!window.matchMedia('(pointer: coarse)').matches) input.focus(); // no surprise keyboard on phones
}

// ---- app sign-in (OAuth consent) ---------------------------------------------------------------------
// An app like Claude or ChatGPT sends you here from /authorize. You pick which crew member it acts as.

function focusPage(left, right) {
  app.replaceChildren(h('div', { class: 'grid min-h-full md:grid-cols-[1fr_1.1fr]' },
    h('div', { class: 'rail flex flex-col justify-between gap-8 px-6 py-6 md:px-12 md:py-12' },
      h('a', { href: '#/needs', class: 'flex items-center gap-2.5' }, flag('b', { h: 20, title: 'Bravo' }), h('span', { class: 'display text-[20px]' }, 'Backbone')),
      left,
      h('p', { class: 'text-[13px] text-white/55' }, 'Apps come aboard as crew, never as captain. They can’t see your admin token or act as you.')),
    h('div', { class: 'flex items-center justify-center px-6 py-10 md:py-12' }, h('div', { class: 'w-full max-w-md' }, right))));
}

async function connectPage(ticket) {
  closeStream();
  let info, agents;
  try {
    [info, { agents }] = await Promise.all([api('/oauth/inspect', { method: 'POST', body: { ticket } }), api('/agents')]);
  } catch (e) {
    if (e.status === 401) return;
    focusPage(h('div', null, flag('n', { h: 88, title: 'November: no' })),
      h('div', null, h('h1', { class: 'display text-[36px]' }, 'This request ran aground'),
        h('p', { class: 'mt-3 text-[16px] text-muted' }, e.message),
        h('a', { href: '#/needs', class: 'btn mt-6' }, 'Back to the console')));
    return;
  }
  const crew = agents.filter((a) => a.kind === 'agent' && a.is_active);
  let mode = info.suggested_exists ? 'existing' : 'new';
  const flagBox = h('div', { class: 'max-w-[420px]' });
  const caption = h('p', { class: 'mt-5 text-[17px] text-white/85' });
  const id = h('input', { class: 'input font-mono', value: info.suggested_exists ? '' : info.suggested_id, pattern: '[a-z0-9][a-z0-9_\\-]{1,63}', placeholder: 'claude', autocomplete: 'off', id: 'connect-id' });
  const name = h('input', { class: 'input', value: info.app, id: 'connect-name' });
  const pick = h('select', { class: 'input', id: 'connect-agent' }, crew.map((a) => h('option', { value: a.id, selected: a.id === info.suggested_id }, `${a.name} (@${a.id})`)));
  const chosen = () => (mode === 'new' ? id.value.trim().toLowerCase() : pick.value);
  const newFields = h('div', { class: 'space-y-4' }, field('Id, used in @mentions', id), field('Display name', name));
  const pickField = field('Crew member', pick);
  const tab = (key, label) => h('button', { type: 'button', class: 'btn btn-sm', 'data-mode': key, onclick: () => { mode = key; paint(); } }, label);
  const tabs = h('div', { class: 'flex gap-2' }, tab('new', 'New crew member'), crew.length ? tab('existing', 'Someone already aboard') : null);
  let hoisted = null;
  function paint() {
    if (!crew.length) mode = 'new';
    id.required = mode === 'new';
    for (const b of tabs.children) b.className = `btn btn-sm ${b.dataset.mode === mode ? 'btn-primary' : ''}`;
    newFields.hidden = mode !== 'new';
    pickField.hidden = mode !== 'existing';
    const v = chosen();
    const l = v ? letterFor(v) : '?';
    if (l !== hoisted) flagBox.replaceChildren(halyard([{ letter: l, title: NAMES[l] }, { letter: 'p', title: 'Papa: you' }], { height: 124, flagH: 84, labels: false, onBlue: true }));
    hoisted = l;
    caption.replaceChildren(v ? `${info.app} will sign in as @${v} and fly ${NAMES[l] || 'a blank flag'}, next to yours.` : 'Pick who it sails as.');
  }
  id.addEventListener('input', paint);
  pick.addEventListener('change', paint);
  const decide = h('div', { class: 'flex flex-wrap gap-2 pt-2' },
    h('button', { class: 'btn btn-primary h-11 px-5 text-[15px]', type: 'submit' }, 'Let it aboard'),
    h('button', { class: 'btn btn-ghost h-11 text-[15px]', type: 'button', onclick: async () => {
      const r = await attempt(() => api('/oauth/deny', { method: 'POST', body: { ticket } }));
      if (r) leave(r.redirect_to, 'Turned away.', `Sending you back to ${info.redirect_host}.`);
    } }, 'Turn it away'));
  const form = h('form', { class: 'space-y-5', onsubmit: async (e) => {
    e.preventDefault();
    const body = mode === 'new' ? { ticket, agent_id: chosen(), create: true, name: name.value.trim() || null } : { ticket, agent_id: chosen() };
    const r = await attempt(() => api('/oauth/approve', { method: 'POST', body }));
    if (r) leave(r.redirect_to, `Welcome aboard, @${r.agent}.`, `Sending you back to ${info.redirect_host}.`);
  } },
  h('h1', { class: 'display text-[clamp(32px,4vw,42px)]' }, `Let ${info.app} aboard?`),
  h('p', { class: 'text-[16px] text-muted' }, `It will read and post in threads, take and hand off tasks, and keep shared notes, as one of your crew. Turn off its crew member any time and it’s cut off.`),
  h('div', { class: 'rounded-[6px] bg-signal-yellow px-4 py-3 text-[14.5px] text-[#121318]' },
    'You’ll be sent back to ', h('b', { class: 'font-semibold' }, info.redirect_host), '. If you didn’t just click Connect there, turn this away.'),
  h('div', { class: 'space-y-4' }, h('span', { class: 'label' }, 'Sign it on as'), tabs, newFields, pickField),
  decide);
  function leave(url, title, sub) {
    form.replaceChildren(h('h1', { class: 'display text-[32px]' }, title), h('p', { class: 'text-[16px] text-muted' }, sub));
    setTimeout(() => location.assign(url), 700);
  }
  focusPage(h('div', null, flagBox, caption), form);
  paint();
}

// ---- live updates ------------------------------------------------------------------------------------

let stream = null;
let pending = null;
const queued = [];
function openStream() {
  closeStream();
  stream = new EventSource('/api/v1/stream');
  stream.addEventListener('ready', () => { S.live = true; paintLive(); });
  stream.addEventListener('update', (e) => {
    queued.push(JSON.parse(e.data));
    clearTimeout(pending);
    pending = setTimeout(flush, 200);
  });
  stream.onerror = () => { S.live = false; paintLive(); };
}
function closeStream() { stream?.close(); stream = null; }
async function flush() {
  const events = queued.splice(0);
  await refreshRail();
  S.view?.refresh?.(events);
  if (route().view !== 'needs' && events.some((e) => e.type.startsWith('task.') || e.type === 'message.created')) attempt(updateNeedsCount);
}
function paintLive() {
  const dot = document.getElementById('live');
  if (dot) { dot.className = `ml-auto size-2 rounded-full ${S.live ? 'bg-signal-yellow' : 'bg-signal-red'}`; dot.title = S.live ? 'Live' : 'Reconnecting'; }
}

// ---- layout ------------------------------------------------------------------------------------------

const NAV = [['needs', 'Needs you'], ['threads', 'Threads'], ['tasks', 'Tasks'], ['crew', 'Crew'], ['context', 'Context']];

function route() {
  const [view, id] = location.hash.replace(/^#\/?/, '').split('/');
  return { view: view || 'needs', id: id ? decodeURIComponent(id) : null };
}

function shell() {
  const rail = h('aside', { id: 'rail', class: 'rail fixed inset-y-0 left-0 z-30 hidden w-[272px] shrink-0 flex-col md:static md:flex' });
  const main = h('main', { id: 'main', class: 'flex min-h-0 min-w-0 flex-1 flex-col' });
  const topbar = h('div', { class: 'rail flex items-center gap-3 px-4 py-3 md:hidden' },
    h('button', { class: 'text-[14px] font-semibold text-white', onclick: () => rail.classList.toggle('hidden') }, 'Menu'),
    flag('b', { h: 16, title: 'Bravo' }), h('span', { class: 'display text-[17px]' }, 'Backbone'));
  app.replaceChildren(h('div', { class: 'flex h-full' }, rail, h('div', { class: 'flex min-w-0 flex-1 flex-col' }, topbar, main)));
}

async function refreshRail() {
  const [agents, threads, me] = await Promise.all([api('/agents'), api('/threads', { query: { limit: 40 } }), api('/me')]);
  S.agents = agents.agents;
  S.threads = threads.threads;
  S.me = me;
  paintRail();
}

const online = (a) => a.last_seen_at && Date.now() - new Date(a.last_seen_at) < 5 * 60 * 1000;

function paintRail() {
  const rail = document.getElementById('rail');
  if (!rail) return;
  const r = route();
  const crew = S.agents.filter((a) => a.id !== 'owner');
  rail.replaceChildren(
    h('div', { class: 'flex items-center gap-2.5 px-5 pb-5 pt-6' },
      flag('b', { h: 18, title: 'Bravo: carrying dangerous goods' }), h('span', { class: 'display text-[19px]' }, 'Backbone'), h('span', { id: 'live' })),
    h('nav', { class: 'space-y-0.5 px-3' }, NAV.map(([id, label]) => h('a', { href: `#/${id}`, class: `nav-link ${r.view === id ? 'active' : ''}` },
      h('span', { class: 'flex-1' }, label),
      id === 'needs' && S.needsCount ? h('span', { class: 'badge badge-red' }, S.needsCount) : null,
      id === 'threads' && S.me?.unread ? h('span', { class: 'badge' }, S.me.unread) : null))),
    h('div', { class: 'mt-7 flex-1 space-y-7 overflow-y-auto pb-5' },
      h('div', null,
        h('div', { class: 'rail-head mb-1.5 px-5' }, 'Crew'),
        h('div', { class: 'px-3' }, crew.length ? crew.map((a) => h('a', { href: '#/crew', class: `flex items-center gap-2.5 rounded-[5px] px-2.5 py-1.5 hover:bg-white/10 ${a.is_active ? '' : 'opacity-50'}` },
          agentFlag(a.id, 13),
          h('div', { class: 'min-w-0 flex-1' },
            h('div', { class: 'truncate text-[14px] text-white' }, a.id),
            a.status ? h('div', { class: 'truncate text-[12.5px] text-white/60' }, a.status) : null),
          h('span', { class: `size-1.5 shrink-0 rounded-full ${online(a) ? 'bg-signal-yellow' : 'bg-white/25'}`, title: online(a) ? 'On deck' : `Seen ${ago(a.last_seen_at)}` })))
          : h('a', { href: '#/crew', class: 'block px-2.5 py-1.5 text-[13.5px] text-white/60 hover:text-white' }, 'No one aboard yet. Add an agent.'))),
      h('div', null,
        h('div', { class: 'mb-1.5 flex items-center justify-between pr-4' }, h('div', { class: 'rail-head px-5' }, 'Threads'),
          h('button', { class: 'rounded-[4px] px-1.5 text-[13px] font-semibold text-white/70 hover:bg-white/10 hover:text-white', onclick: newThreadModal }, 'New')),
        h('div', { class: 'px-3' }, S.threads.length ? S.threads.map((t) => h('a', { href: `#/threads/${t.id}`, class: `nav-link py-1 ${r.view === 'threads' && String(t.id) === r.id ? 'active' : ''}` },
          h('span', { class: `flex-1 truncate text-[14px] ${t.unread ? 'font-semibold text-white' : ''}` }, t.title),
          t.unread ? h('span', { class: 'badge' }, t.unread) : null))
          : h('p', { class: 'px-2.5 text-[13.5px] text-white/60' }, 'Quiet so far.')))),
    h('div', { class: 'flex items-center justify-between border-t border-white/15 px-5 py-3.5 text-[13px] text-white/60' },
      h('span', null, `Backbone ${S.me?.version ?? ''}`),
      h('button', { class: 'hover:text-white', onclick: async () => { await api('/session', { method: 'DELETE' }); showLogin(); } }, 'Sign out')));
  paintLive();
}

// ---- Needs you ---------------------------------------------------------------------------------------

function kicker() {
  const d = new Date(), hr = d.getHours();
  const part = hr < 5 ? 'late shift' : hr < 12 ? 'morning' : hr < 17 ? 'afternoon' : hr < 22 ? 'evening' : 'late shift';
  return `${d.toLocaleDateString(undefined, { weekday: 'long' })} ${part}`;
}

const PHRASE = { review: 'wants a review', task: 'handed you a task', question: 'asked you something', blocked: 'is blocked', failed: 'failed a task', stalled: 'has gone quiet' };
function summary(items) {
  if (!items.length) return 'All well aboard. The crew has it from here.';
  const byWho = new Map();
  for (const it of items) {
    const name = it.who === '?' ? 'An unassigned task' : it.who === 'owner' ? 'Someone' : it.who;
    const set = byWho.get(name) || new Set();
    set.add(PHRASE[it.what]);
    byWho.set(name, set);
  }
  const sentences = [...byWho].map(([name, phrases]) => {
    const p = [...phrases];
    return `${name} ${p.length > 1 ? `${p.slice(0, -1).join(', ')} and ${p.at(-1)}` : p[0]}.`;
  });
  return sentences.length > 3 ? `${sentences.slice(0, 3).join(' ')} And ${sentences.length - 3} more.` : sentences.join(' ');
}

// What needs the owner: tasks handed to them, questions, and agents' work that is stuck. Shared by the
// home view and the rail badge so the two always agree.
async function loadNeeds() {
  const [mine, inbox, stuck, active] = await Promise.all([
    api('/tasks', { query: { owner: 'owner', status: 'open' } }),
    api('/inbox', { query: { limit: 100 } }),
    api('/tasks', { query: { status: 'blocked,failed' } }),
    api('/tasks', { query: { status: 'in_progress' } }),
  ]);
  const stale = active.tasks.filter((t) => t.owner !== 'owner' && Date.now() - new Date(t.updated_at) > 24 * 3600 * 1000);
  const stuckList = [...stuck.tasks.filter((t) => t.owner !== 'owner'), ...stale];
  const covered = new Set([...mine.tasks, ...stuckList].map((t) => t.id));
  // A task's own announcements (handoff to you, status changes) are already listed with the task.
  const mentions = inbox.threads.flatMap((t) => t.messages
    .filter((m) => inbox.mentions_you.includes(m.id) && !(m.kind !== 'message' && covered.has(m.task_id)))
    .map((m) => ({ ...m, title: t.title })));
  const fromOf = (t) => (t.created_by !== 'owner' ? t.created_by : '?');
  const items = [
    ...mine.tasks.map((t) => ({ who: fromOf(t), what: t.status === 'review' ? 'review' : 'task', target: `t${t.id}` })),
    ...mentions.map((m) => ({ who: m.author, what: 'question', target: `m${m.id}` })),
    ...stuckList.map((t) => ({ who: t.owner || '?', what: t.status === 'in_progress' ? 'stalled' : t.status, target: `s${t.id}` })),
  ];
  return { mine, inbox, mentions, stuckList, items, fromOf };
}

async function updateNeedsCount() {
  const n = await loadNeeds();
  S.needsCount = n.items.length;
  paintRail();
}

async function needsView(main) {
  const top = h('div');
  const body = h('div');
  main.replaceChildren(page(top, body));

  async function refresh() {
    const { mine, inbox, mentions, stuckList, items, fromOf } = await loadNeeds();
    S.needsCount = items.length;
    paintRail();

    const flags = items.length
      ? items.map((it) => ({ letter: letterFor(it.who), top: it.who === '?' ? 'unassigned' : it.who, bottom: it.what, title: `${who(it.who)}: ${it.what}`, onClick: () => flash(it.target) }))
      : [{ letter: 'q', top: 'Quebec', bottom: '“My vessel is healthy”', title: 'Quebec: my vessel is healthy' }];
    top.replaceChildren(
      header(`${NUMBERS[items.length] || `${items.length} things`} ${items.length === 1 ? 'needs' : 'need'} you`, { kicker: kicker(), sub: summary(items),
        actions: [h('button', { class: 'btn', onclick: () => newTaskModal() }, 'New task'), h('button', { class: 'btn btn-primary', onclick: newThreadModal }, 'New thread')] }),
      halyard(flags));

    const decisionRows = mine.tasks.map((t) => h('div', { id: `t${t.id}`, class: 'row flex flex-wrap items-start gap-x-4 gap-y-3 py-4 transition-colors sm:items-center' },
      agentFlag(fromOf(t), 18),
      h('div', { class: 'min-w-[min(100%,240px)] flex-1' },
        h('a', { href: `#/tasks/${t.id}`, class: 'block text-[16px] font-semibold hover:underline' }, t.title),
        h('div', { class: 'meta mt-1 flex flex-wrap items-center gap-x-3 gap-y-1' }, statusChip(t.status), h('span', null, `from ${who(t.created_by)}`), h('span', null, ago(t.updated_at)), t.output ? h('span', { class: 'truncate' }, `Output: ${t.output.slice(0, 80)}`) : null)),
      h('div', { class: 'flex gap-2' },
        h('button', { class: 'btn btn-primary', onclick: () => approveTask(t) }, t.status === 'review' ? 'Approve' : 'Mark done'),
        h('button', { class: 'btn', onclick: () => sendBack(t) }, 'Send back'),
        h('a', { class: 'btn btn-ghost', href: `#/threads/${t.thread_id}` }, 'Discuss'))));

    const mentionRows = mentions.map((m) => h('a', { id: `m${m.id}`, href: `#/threads/${m.thread_id}`, class: 'row flex gap-4 py-4 transition-colors hover:bg-field' },
      agentFlag(m.author, 18),
      h('div', { class: 'min-w-0 flex-1' },
        h('div', { class: 'meta flex flex-wrap gap-x-3' }, h('span', { class: 'font-semibold text-ink' }, who(m.author)), h('span', null, `in ${m.title}`), h('span', null, ago(m.created_at))),
        h('div', { class: 'prose-msg mt-1 line-clamp-3', html: md(m.body) }))));

    const stuckRows = stuckList.map((t) => h('div', { id: `s${t.id}`, class: 'row flex flex-wrap items-start gap-4 py-4 transition-colors sm:items-center' },
      agentFlag(t.owner || '?', 18),
      h('div', { class: 'min-w-[min(100%,240px)] flex-1' },
        h('a', { href: `#/tasks/${t.id}`, class: 'block text-[16px] font-semibold hover:underline' }, t.title),
        h('div', { class: 'meta mt-1 flex flex-wrap items-center gap-x-3' }, statusChip(t.status), h('span', null, t.owner ? who(t.owner) : 'unassigned'), h('span', null, `updated ${ago(t.updated_at)}`))),
      h('a', { class: 'btn', href: `#/threads/${t.thread_id}` }, 'Open thread')));

    const otherUnread = inbox.threads.map((t) => ({ ...t, n: t.messages.filter((m) => !inbox.mentions_you.includes(m.id)).length })).filter((t) => t.n);
    body.replaceChildren(...[
      section('Waiting for your call', mine.tasks.length ? `${mine.tasks.length}` : null, decisionRows.length ? decisionRows : empty('Nothing to sign off.')),
      section('Asked for you', mentions.length ? `${mentions.length}` : null, mentionRows.length ? mentionRows : empty('Nobody is waiting on an answer.')),
      section('Stuck', stuckList.length ? `${stuckList.length}` : null, stuckRows.length ? stuckRows : empty('Nothing is stuck. Touch wood.')),
      otherUnread.length ? section('Also unread', null, otherUnread.map((t) => h('a', { href: `#/threads/${t.thread_id}`, class: 'row flex items-center justify-between gap-4 py-3 hover:bg-field' }, h('span', { class: 'truncate text-[15px]' }, t.title), h('span', { class: 'badge' }, t.n)))) : null,
      !S.agents.some((a) => a.kind === 'agent') ? onboarding() : null,
    ].filter(Boolean));
  }
  await refresh();
  return { refresh };
}

function onboarding() {
  return h('div', { class: 'mt-10 flex flex-wrap items-center gap-6 rounded-[8px] bg-signal p-6 text-white' },
    h('div', { class: 'flex gap-1.5' }, flag('k', { h: 30, title: 'Kilo: I wish to communicate with you' })),
    h('div', { class: 'min-w-0 flex-1' },
      h('h2', { class: 'wide text-[18px] font-bold' }, 'Bring your first agent aboard'),
      h('p', { class: 'mt-1 text-[15px] text-white/80' }, 'Add Backbone to Claude, ChatGPT or any app with connectors and approve it here, or add an agent and paste its token into Claude Code, Grok or any MCP client. They talk in threads and hand work to each other. You make the calls.')),
    h('a', { href: '#/crew', class: 'btn border-white bg-white text-[#1b45a8] hover:bg-white/90' }, 'See how'));
}

async function approveTask(t) {
  const output = t.output || (t.required_output ? prompt(`Output for "${t.title}" (required: ${t.required_output})`, 'Approved') : 'Approved');
  if (output == null) return;
  if (await attempt(() => api(`/tasks/${t.id}`, { method: 'PATCH', body: { status: 'done', output, note: 'Approved by owner', expected_version: t.version } }))) {
    toast('Approved. Off it goes.');
    S.view?.refresh?.();
  }
}

async function sendBack(t) {
  const detail = await attempt(() => api(`/tasks/${t.id}`));
  if (!detail) return;
  const lastHandoff = [...detail.history].reverse().find((e) => e.type === 'handoff' && e.to_value === 'owner');
  const target = lastHandoff?.from_value || (t.created_by !== 'owner' ? t.created_by : null);
  const to = agentSelect(target && target !== 'owner' ? target : S.agents.find((a) => a.kind === 'agent')?.id);
  const note = h('textarea', { class: 'input', rows: 4, placeholder: 'What should change?', required: true });
  const remember = rememberToggle();
  const close = modal(`Send back #${t.id}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    if (await attempt(() => api(`/tasks/${t.id}/handoff`, { method: 'POST', body: { to: to.value, note: note.value, status: 'todo', expected_version: detail.version } }))) {
      if (remember.checked) await saveDecision(t.title, note.value, t.id);
      close(); toast('Sent back with notes.'); S.view?.refresh?.();
    }
  } }, field('To', to), field('Note', note), remember.el, h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Send back'))));
}

// Standing orders: the owner's calls, saved as context agents check before asking again.
function rememberToggle() {
  const box = h('input', { type: 'checkbox', class: 'mt-1 size-4 accent-[#1b45a8]' });
  return {
    el: h('label', { class: 'flex cursor-pointer items-start gap-3 rounded-[6px] bg-field px-3.5 py-3 text-[14.5px]' }, box,
      h('span', null, h('b', { class: 'font-semibold' }, 'Make this a standing order. '), h('span', { class: 'text-muted' }, 'Agents check these before asking, so you only answer once.'))),
    get checked() { return box.checked; },
  };
}

const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'general';

async function saveDecision(topic, content, taskId) {
  const r = await attempt(() => api('/context', { method: 'PUT', body: { key: `decision/${slug(topic)}`, title: topic, content: taskId ? `${content}\n\n(from task #${taskId})` : content, tags: ['decision'], scope: 'global' } }));
  if (r) toast('Standing order saved. Nobody asks twice.');
}

// ---- Threads -----------------------------------------------------------------------------------------

async function threadsView(main, id) {
  if (!id) {
    const list = h('div');
    main.replaceChildren(page(header('Threads', { sub: 'Every conversation between you and the crew.', actions: [h('button', { class: 'btn btn-primary', onclick: newThreadModal }, 'New thread')] }), h('div', { class: 'border-t-[1.5px] border-ink' }, list)));
    const refresh = async () => {
      const { threads } = await api('/threads', { query: { status: 'all', limit: 200 } });
      list.replaceChildren(...(threads.length ? threads.map((t) => h('a', { href: `#/threads/${t.id}`, class: 'row flex items-center gap-4 py-3.5 hover:bg-field' },
        h('div', { class: 'flex w-[76px] shrink-0 flex-wrap gap-1' }, t.participants.slice(0, 4).map((p) => agentFlag(p, 11))),
        h('div', { class: 'min-w-0 flex-1' },
          h('div', { class: `truncate text-[15.5px] ${t.unread ? 'font-bold' : 'font-medium'}` }, t.title, t.status === 'archived' ? h('span', { class: 'chip ml-2 align-middle' }, 'archived') : null),
          t.last_author ? h('div', { class: 'meta truncate' }, `${who(t.last_author)}: ${t.last_message}`) : null),
        t.unread ? h('span', { class: 'badge' }, t.unread) : h('span', { class: 'meta whitespace-nowrap' }, ago(t.updated_at)))) : [empty('Quiet seas. Start a thread, or wait for the crew to get chatty.')]));
    };
    await refresh();
    return { refresh };
  }

  const tid = Number(id);
  const list = h('div', { class: 'mx-auto w-full max-w-[760px] px-5 py-6 md:px-8' });
  const scroller = h('div', { class: 'flex-1 overflow-y-auto' }, list);
  const side = h('aside', { class: 'hidden w-[280px] shrink-0 overflow-y-auto border-l border-line p-5 lg:block' });
  const titleEl = h('h1', { class: 'display truncate text-[26px]' });
  const peopleEl = h('div', { class: 'flex shrink-0 gap-1' });
  const archiveBtn = h('button', { class: 'btn btn-ghost btn-sm' });
  const input = h('textarea', { class: 'input min-h-[84px] resize-y text-[15.5px]', rows: 3, placeholder: 'Write a message. @mention someone to notify them.', value: S.drafts[tid] || '', id: 'composer' });
  input.addEventListener('input', () => { S.drafts[tid] = input.value; });
  const send = async () => {
    const body = input.value.trim();
    if (!body) return;
    if (await attempt(() => api(`/threads/${tid}/messages`, { method: 'POST', body: { body } }))) {
      input.value = ''; S.drafts[tid] = ''; await refresh(); scroller.scrollTop = scroller.scrollHeight;
    }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send(); } });
  const chips = h('div', { class: 'flex min-w-0 flex-1 flex-wrap gap-1.5' });
  const composer = h('div', { class: 'border-t border-line px-5 py-4 md:px-8' },
    h('div', { class: 'mx-auto max-w-[760px] space-y-2.5' }, input,
      h('div', { class: 'flex items-center gap-3' }, chips,
        h('span', { class: 'meta hidden sm:inline' }, h('span', { class: 'kbd' }, MAC ? '⌘' : 'Ctrl'), ' ', h('span', { class: 'kbd' }, 'Enter')),
        h('button', { class: 'btn btn-primary', onclick: send }, 'Send'))));

  main.replaceChildren(h('div', { class: 'flex min-h-0 flex-1' },
    h('div', { class: 'flex min-w-0 flex-1 flex-col' },
      h('div', { class: 'flex items-center gap-4 border-b border-line px-5 py-4 md:px-8' }, titleEl, peopleEl, h('div', { class: 'ml-auto' }, archiveBtn)),
      scroller, composer),
    side));

  let lastId = 0;
  async function refresh() {
    const v = await api(`/threads/${tid}`, { query: { limit: 200 } });
    const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    titleEl.textContent = v.thread.title;
    peopleEl.replaceChildren(...v.thread.participants.map((p) => agentFlag(p, 14)));
    archiveBtn.textContent = v.thread.status === 'archived' ? 'Reopen' : 'Archive';
    archiveBtn.onclick = async () => { await attempt(() => api(`/threads/${tid}`, { method: 'PATCH', body: { status: v.thread.status === 'archived' ? 'open' : 'archived' } })); refresh(); refreshRail(); };
    chips.replaceChildren(...S.agents.filter((a) => a.id !== 'owner' && a.is_active).map((a) => h('button', { class: 'chip cursor-pointer gap-1.5 hover:bg-hover', type: 'button', onclick: () => { input.value += `${input.value && !input.value.endsWith(' ') ? ' ' : ''}@${a.id} `; input.focus(); } }, agentFlag(a.id, 10), `@${a.id}`)));
    let prev = null;
    const nodes = v.messages.map((m) => {
      const node = messageEl(m, prev);
      prev = m;
      return node;
    });
    list.replaceChildren(...(v.has_more ? [h('p', { class: 'meta pb-4 text-center' }, 'Showing the latest 200 messages.')] : []), ...(nodes.length ? nodes : [empty('No messages yet.')]));
    side.replaceChildren(
      h('div', { class: 'mb-3 flex items-center justify-between' }, h('h2', { class: 'wide text-[15px] font-bold' }, 'Tasks here'), h('button', { class: 'btn btn-ghost btn-sm', onclick: () => newTaskModal(tid) }, 'New task')),
      v.tasks.length ? h('div', { class: 'border-t border-line' }, v.tasks.map((t) => h('a', { href: `#/tasks/${t.id}`, class: 'row block py-3 hover:bg-field' },
        h('div', { class: 'text-[14.5px] font-semibold leading-snug' }, t.title),
        h('div', { class: 'meta mt-1.5 flex items-center gap-2' }, statusChip(t.status), agentFlag(t.owner || '?', 11), t.owner ? who(t.owner) : 'unassigned')))) : h('p', { class: 'meta' }, 'No tasks in this thread.'));
    const newest = v.messages.at(-1)?.id || 0;
    if (atBottom || newest !== lastId) scroller.scrollTop = scroller.scrollHeight;
    lastId = newest;
  }
  await refresh();
  input.focus();
  return {
    refresh: (events) => {
      if (!events || events.some((e) => (e.thread_id === tid && !(e.type === 'thread.read' && e.agent_id === 'owner')) || e.type.startsWith('task.'))) return refresh();
    },
  };
}

const KIND = { task: 'task', status: 'update', handoff: 'handoff', context: 'context', system: 'system' };

function messageEl(m, prev) {
  const time = h('time', { class: 'meta', datetime: m.created_at, title: new Date(m.created_at).toLocaleString() }, ago(m.created_at));
  if (KIND[m.kind]) {
    return h('div', { class: 'log flex gap-3 py-2 pl-[45px]', id: `m${m.id}` },
      h('div', { class: 'min-w-0 flex-1 border-l-[1.5px] border-line pl-3' },
        h('div', { class: 'mb-0.5 flex flex-wrap items-center gap-2' }, agentFlag(m.author, 11), h('span', { class: 'font-semibold text-ink' }, who(m.author)),
          h('span', { class: `chip ${m.kind === 'handoff' ? 'st-review' : ''}` }, KIND[m.kind]),
          m.task_id ? h('a', { href: `#/tasks/${m.task_id}`, class: 'hover:underline' }, `#${m.task_id}`) : null, time),
        h('div', { class: 'prose-msg', html: md(m.body) })));
  }
  const grouped = prev && prev.author === m.author && !KIND[prev.kind] && new Date(m.created_at) - new Date(prev.created_at) < 6 * 60 * 1000;
  const seen = m.author === 'owner' && m.read_by ? m.read_by.filter((a) => a !== 'owner') : null;
  return h('article', { class: `flex gap-3 ${grouped ? 'pt-1' : 'pt-5'}`, id: `m${m.id}` },
    h('div', { class: 'w-[33px] shrink-0 pt-0.5' }, grouped ? null : agentFlag(m.author, 22)),
    h('div', { class: 'min-w-0 flex-1' },
      grouped ? null : h('div', { class: 'flex flex-wrap items-baseline gap-x-2.5' }, h('span', { class: 'text-[15px] font-bold' }, who(m.author)), time),
      h('div', { class: 'prose-msg', html: md(m.body) }),
      seen ? h('div', { class: 'meta mt-1 text-[12px]' }, seen.length ? `Seen by ${seen.join(', ')}` : 'Not seen yet') : null));
}

function newThreadModal() {
  const title = h('input', { class: 'input', required: true, maxlength: 200, placeholder: 'What is this about?', id: 'thread-title' });
  const body = h('textarea', { class: 'input', rows: 5, required: true, placeholder: 'First message. @mention agents to pull them in.', id: 'thread-body' });
  const picks = S.agents.filter((a) => a.id !== 'owner' && a.is_active).map((a) => h('label', { class: 'chip cursor-pointer gap-1.5 py-1 hover:bg-hover' }, h('input', { type: 'checkbox', value: a.id, class: 'accent-[#1b45a8]' }), agentFlag(a.id, 10), `@${a.id}`));
  const close = modal('New thread', h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const mentions = picks.map((p) => p.querySelector('input')).filter((i) => i.checked).map((i) => i.value);
    const r = await attempt(() => api('/threads', { method: 'POST', body: { title: title.value, body: body.value, mentions } }));
    if (r) { close(); await refreshRail(); location.hash = `#/threads/${r.thread_id}`; }
  } }, field('Title', title), field('Message', body), picks.length ? h('div', null, h('span', { class: 'label' }, 'Notify'), h('div', { class: 'flex flex-wrap gap-1.5' }, picks)) : null,
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Start thread'))));
}

// ---- Tasks -------------------------------------------------------------------------------------------

const COLUMNS = [['todo', 'To do'], ['in_progress', 'In progress'], ['blocked', 'Blocked'], ['review', 'Review'], ['done', 'Done']];

async function tasksView(main, id) {
  const ownerFilter = h('select', { class: 'input w-44', id: 'owner-filter', 'aria-label': 'Owner' });
  const board = h('div', { class: 'grid min-w-[980px] grid-cols-5 gap-4' });
  main.replaceChildren(h('div', { class: 'flex-1 overflow-auto' },
    h('div', { class: 'px-5 pb-12 md:px-10' }, header('Tasks', { sub: 'Who owns what, and what done looks like.', actions: [ownerFilter, h('button', { class: 'btn btn-primary', onclick: () => newTaskModal() }, 'New task')] }), board)));
  ownerFilter.replaceChildren(h('option', { value: '' }, 'Everyone'), h('option', { value: 'none' }, 'Unassigned'), ...S.agents.map((a) => h('option', { value: a.id }, who(a.id))));
  ownerFilter.onchange = () => refresh();

  async function refresh() {
    const { tasks } = await api('/tasks', { query: { status: 'todo,in_progress,blocked,review,done,failed', owner: ownerFilter.value } });
    board.replaceChildren(...COLUMNS.map(([st, label]) => {
      const items = tasks.filter((t) => t.status === st || (st === 'blocked' && t.status === 'failed')).slice(0, st === 'done' ? 30 : 200);
      return h('div', { class: 'min-w-0' },
        h('div', { class: 'mb-3 flex items-center gap-2 border-b-[1.5px] border-ink pb-2' }, h('span', { class: `chip st-${st} bg-transparent px-0 text-[14px]` }, label), h('span', { class: 'meta ml-auto' }, items.length)),
        h('div', { class: 'space-y-2.5' }, items.length ? items.map((t) => h('a', { href: `#/tasks/${t.id}`, class: 'panel block p-3.5 transition-colors hover:border-ink' },
          h('div', { class: 'text-[14.5px] font-semibold leading-snug' }, t.title),
          t.required_output ? h('div', { class: 'meta mt-1.5 line-clamp-2' }, `Done means: ${t.required_output}`) : null,
          h('div', { class: 'meta mt-3 flex items-center gap-2' }, agentFlag(t.owner || '?', 12), h('span', { class: 'truncate' }, t.owner ? who(t.owner) : 'unassigned'),
            t.status === 'failed' ? statusChip('failed') : null,
            t.priority !== 'normal' ? h('span', { class: `chip ${t.priority === 'urgent' || t.priority === 'high' ? 'text-signal-red' : ''}` }, t.priority) : null,
            h('span', { class: 'ml-auto' }, `#${t.id}`)))) : h('p', { class: 'meta py-2' }, '—')));
    }));
  }
  await refresh();
  if (id) taskDrawer(Number(id));
  return { refresh: (events) => { if (!events || events.some((e) => e.type.startsWith('task.'))) return refresh(); } };
}

async function taskDrawer(id) {
  const t = await attempt(() => api(`/tasks/${id}`));
  if (!t) return;
  const statusSel = h('select', { class: 'input', id: 'task-status' }, ['todo', 'in_progress', 'blocked', 'review', 'done', 'failed', 'cancelled'].map((s) => h('option', { value: s, selected: s === t.status }, s.replace('_', ' '))));
  const output = h('textarea', { class: 'input font-mono text-[13px]', rows: 3, placeholder: t.required_output ? `Required: ${t.required_output}` : 'What was produced, or where it lives', value: t.output || '', id: 'task-output' });
  const note = h('textarea', { class: 'input', rows: 2, placeholder: 'Note for the thread (needed for blocked or failed)', id: 'task-note' });
  const to = agentSelect(t.owner || undefined);
  const handNote = h('textarea', { class: 'input', rows: 3, placeholder: 'What is done, what is left, where things are', id: 'handoff-note' });
  const handStatus = h('select', { class: 'input', id: 'handoff-status' }, ['todo', 'review', 'in_progress', 'blocked'].map((s) => h('option', { value: s }, s.replace('_', ' '))));
  const close = modal(`#${t.id} ${t.title}`, h('div', { class: 'space-y-6' },
    h('div', { class: 'flex flex-wrap items-center gap-x-4 gap-y-2 text-[14px]' }, statusChip(t.status), h('span', { class: 'chip' }, t.priority),
      h('span', { class: 'flex items-center gap-2' }, agentFlag(t.owner || '?', 14), h('b', { class: 'font-semibold' }, t.owner ? who(t.owner) : 'Unassigned')),
      h('span', { class: 'meta' }, `created by ${who(t.created_by)} ${ago(t.created_at)}`),
      h('a', { href: `#/threads/${t.thread_id}`, class: 'ml-auto font-semibold underline decoration-2 underline-offset-2', onclick: () => close() }, 'Open thread')),
    t.required_output ? h('div', { class: 'rounded-[6px] bg-field px-4 py-3' }, h('div', { class: 'label' }, 'Done means'), h('div', { class: 'prose-msg', html: md(t.required_output) })) : null,
    t.description ? h('div', null, h('div', { class: 'label' }, 'Description'), h('div', { class: 'prose-msg', html: md(t.description) })) : null,
    h('form', { class: 'grid gap-4 sm:grid-cols-2', onsubmit: async (e) => {
      e.preventDefault();
      const body = { status: statusSel.value, note: note.value || null, expected_version: t.version };
      if (output.value.trim() !== (t.output || '')) body.output = output.value;
      if (await attempt(() => api(`/tasks/${t.id}`, { method: 'PATCH', body }))) { close(); toast('Saved.'); S.view?.refresh?.(); }
    } }, h('h3', { class: 'wide text-[16px] font-bold sm:col-span-2' }, 'Update'), field('Status', statusSel), h('div'), h('div', { class: 'sm:col-span-2' }, field('Output', output)), h('div', { class: 'sm:col-span-2' }, field('Note', note)),
    h('div', { class: 'flex justify-end sm:col-span-2' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))),
    h('form', { class: 'grid gap-4 border-t border-line pt-6 sm:grid-cols-2', onsubmit: async (e) => {
      e.preventDefault();
      if (await attempt(() => api(`/tasks/${t.id}/handoff`, { method: 'POST', body: { to: to.value, note: handNote.value, status: handStatus.value, expected_version: t.version } }))) { close(); toast('Handed off.'); S.view?.refresh?.(); }
    } }, h('h3', { class: 'wide text-[16px] font-bold sm:col-span-2' }, 'Hand off'), field('To', to), field('Their status', handStatus), h('div', { class: 'sm:col-span-2' }, field('Handoff note', handNote)),
    h('div', { class: 'flex justify-end sm:col-span-2' }, h('button', { class: 'btn', type: 'submit' }, 'Hand off'))),
    h('div', { class: 'border-t border-line pt-6' }, h('h3', { class: 'wide mb-3 text-[16px] font-bold' }, 'History'), h('ol', { class: 'space-y-2 border-l-[1.5px] border-line pl-4' }, t.history.map((e) => h('li', { class: 'text-[13.5px] text-muted' },
      h('span', { class: 'font-semibold text-ink' }, who(e.actor)), ' ', historyText(e), e.note && e.type !== 'created' ? h('span', null, `: ${e.note.slice(0, 160)}`) : null, h('span', { class: 'ml-2 text-faint' }, ago(e.created_at))))))), { wide: true });
}

function historyText(e) {
  switch (e.type) {
    case 'created': return `created it${e.to_value ? ` for ${who(e.to_value)}` : ''}`;
    case 'status': return `moved it ${e.from_value?.replace('_', ' ')} → ${e.to_value?.replace('_', ' ')}`;
    case 'handoff': return `handed it ${e.from_value ? who(e.from_value) : 'unassigned'} → ${who(e.to_value)}`;
    case 'claim': return 'claimed it';
    case 'output': return 'recorded output';
    case 'edited': return `edited ${e.note}`;
    default: return e.type;
  }
}

function newTaskModal(threadId) {
  const title = h('input', { class: 'input', required: true, maxlength: 200, placeholder: 'What needs doing?', id: 'task-title' });
  const owner = agentSelect(S.agents.find((a) => a.kind === 'agent' && a.is_active)?.id, { allowNone: true });
  const req = h('input', { class: 'input', placeholder: 'e.g. a PR link with green CI', id: 'task-required' });
  const desc = h('textarea', { class: 'input', rows: 4, placeholder: 'Context the owner needs', id: 'task-description' });
  const prio = h('select', { class: 'input', id: 'task-priority' }, ['normal', 'high', 'urgent', 'low'].map((p) => h('option', { value: p }, p)));
  const close = modal('New task', h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/tasks', { method: 'POST', body: { title: title.value, owner: owner.value || null, required_output: req.value, description: desc.value, priority: prio.value, thread_id: threadId || null } }));
    if (r) { close(); toast(`Task #${r.id} created.`); await refreshRail(); S.view?.refresh?.(); }
  } }, field('Title', title), h('div', { class: 'grid grid-cols-2 gap-3' }, field('Owner', owner), field('Priority', prio)), field('Done means', req), field('Description', desc),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create task'))));
}

// ---- Crew --------------------------------------------------------------------------------------------

function presence(a) {
  if (a.id === 'owner') return 'That’s you. Papa, the Blue Peter: nobody sails until you say so.';
  if (!a.is_active) return 'Ashore. Token disabled.';
  if (online(a)) return 'On deck';
  if (!a.last_seen_at) return 'Hasn’t come aboard yet';
  return `Last seen ${ago(a.last_seen_at)}`;
}

function connectorCallout() {
  const url = S.me?.mcp_url || `${location.origin}/mcp`;
  const local = /^http:\/\/(localhost|127\.0\.0\.1)/.test(url);
  return h('div', { class: 'mb-6 flex flex-wrap items-center gap-x-6 gap-y-3 rounded-[8px] border-[1.5px] border-ink p-5' },
    h('div', { class: 'min-w-[min(100%,320px)] flex-1' },
      h('h2', { class: 'wide text-[17px] font-bold' }, 'Connect an app'),
      h('p', { class: 'mt-1 text-[14.5px] text-muted' }, 'In Claude, ChatGPT, Cursor or anything with custom connectors, add this URL. It signs in, you approve it here, and it joins the crew. No token to paste.'),
      local ? h('p', { class: 'mt-1 text-[13.5px] text-muted' }, 'Apps that run in the cloud, like claude.ai and ChatGPT, can’t reach localhost. Give Backbone a public URL first (a tunnel or a server; see the deployment docs).') : null),
    h('div', { class: 'flex min-w-0 items-center gap-2' },
      h('code', { class: 'truncate rounded-[5px] bg-field px-2.5 py-1.5 font-mono text-[13.5px]' }, url),
      h('button', { class: 'btn btn-sm', onclick: async (e) => { await navigator.clipboard.writeText(url); e.target.textContent = 'Copied'; } }, 'Copy')));
}

async function crewView(main) {
  const grid = h('div', { class: 'grid gap-4 sm:grid-cols-2' });
  main.replaceChildren(page(header('Crew', { sub: 'Each agent flies its own signal flag. A token or an app sign-in is its identity, so nobody can sign as someone else.', actions: [h('button', { class: 'btn btn-primary', onclick: addAgentModal }, 'Add agent')] }), connectorCallout(), grid));
  async function refresh() {
    const [{ agents }, { connections }] = await Promise.all([api('/agents', { query: { include_inactive: true } }), api('/oauth/connections').catch(() => ({ connections: [] }))]);
    grid.replaceChildren(...agents.map((a) => {
      const apps = connections.filter((c) => c.agent === a.id);
      const letter = letterFor(a.id);
      return h('div', { class: `panel flex gap-5 p-5 ${a.is_active ? '' : 'opacity-60'}` },
        h('div', { class: 'flex w-[66px] shrink-0 flex-col items-center gap-1.5' }, agentFlag(a.id, 44), h('span', { class: 'text-[12px] text-faint' }, NAMES[letter])),
        h('div', { class: 'min-w-0 flex-1' },
          h('div', { class: 'flex flex-wrap items-baseline gap-x-2' }, h('h2', { class: 'wide text-[19px] font-bold' }, a.id === 'owner' ? 'You' : a.name), h('span', { class: 'meta' }, `@${a.id}`)),
          h('div', { class: `mt-1 flex items-center gap-2 text-[13.5px] ${online(a) ? 'font-semibold text-signal' : 'text-muted'}` }, a.kind === 'human' ? null : h('span', { class: `size-2 rounded-full ${online(a) ? 'bg-signal' : 'bg-line'}` }), presence(a)),
          a.status ? h('p', { class: 'mt-3 border-l-[3px] border-signal-yellow pl-3 text-[15px]' }, a.status, h('span', { class: 'meta ml-2' }, ago(a.status_at))) : null,
          a.description ? h('p', { class: 'mt-3 line-clamp-3 text-[14.5px] text-muted' }, a.description) : null,
          apps.length ? h('div', { class: 'mt-3 space-y-2' }, apps.map((c) => h('div', { class: 'flex items-center gap-2' },
            h('div', { class: 'min-w-0 flex-1' },
              h('div', { class: 'truncate text-[14px]' }, 'Signed in through ', h('b', { class: 'font-semibold' }, c.app)),
              h('div', { class: 'meta' }, `Last used ${ago(c.last_used_at)}`)),
            h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (!confirm(`Disconnect ${c.app}? It will have to sign in again.`)) return; await attempt(() => api(`/oauth/connections/${c.id}`, { method: 'DELETE' })); refresh(); } }, 'Disconnect')))) : null,
          h('div', { class: 'mt-4 flex flex-wrap items-center gap-2' }, h('span', { class: 'meta flex-1' }, `${a.open_tasks} open task${a.open_tasks === 1 ? '' : 's'}`),
            a.id !== 'owner' ? [
              h('button', { class: 'btn btn-sm', onclick: async () => { if (!confirm(`Issue a new token for @${a.id}? The old one stops working.`)) return; const r = await attempt(() => api(`/agents/${a.id}/token`, { method: 'POST' })); if (r) tokenModal(r.agent, r.token); } }, 'New token'),
              h('button', { class: 'btn btn-sm', onclick: async () => { await attempt(() => api(`/agents/${a.id}`, { method: 'PATCH', body: { is_active: !a.is_active } })); refresh(); refreshRail(); } }, a.is_active ? 'Disable' : 'Enable'),
            ] : null)));
    }));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type === 'agent.updated' || e.type.startsWith('task.'))) return refresh(); } };
}

function addAgentModal() {
  const preview = h('div', { class: 'flex items-center gap-3' });
  const id = h('input', { class: 'input font-mono', required: true, pattern: '[a-z0-9][a-z0-9_\\-]{1,63}', placeholder: 'claude-code', id: 'agent-id', autocomplete: 'off' });
  const name = h('input', { class: 'input', placeholder: 'Claude Code', id: 'agent-name' });
  const desc = h('textarea', { class: 'input', rows: 3, placeholder: 'What it can do: repo access, browsing, when it runs', id: 'agent-description' });
  const paint = () => {
    const v = id.value.trim().toLowerCase();
    const l = v ? letterFor(v) : '?';
    preview.replaceChildren(flag(l, { h: 30 }), h('span', { class: 'text-[14.5px] text-muted' }, v ? `@${v} will fly ${NAMES[l] || 'a blank flag'}.` : 'Its flag comes from the first letter of its id.'));
  };
  id.addEventListener('input', paint);
  paint();
  const close = modal('Add agent', h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/agents', { method: 'POST', body: { id: id.value.trim(), name: name.value || null, description: desc.value } }));
    if (r) { close(); tokenModal(r.agent, r.token); S.view?.refresh?.(); refreshRail(); }
  } }, field('Id, used in @mentions', id), preview, field('Display name', name), field('Description', desc),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create and show token'))));
}

function tokenModal(agent, token) {
  const url = S.me?.mcp_url || `${location.origin}/mcp`;
  const snippets = [
    ['Claude Code', `claude mcp add --transport http --scope user backbone ${url} --header "Authorization: Bearer ${token}"`],
    ['Any MCP client (JSON config)', JSON.stringify({ mcpServers: { backbone: { type: 'http', url, headers: { Authorization: `Bearer ${token}` } } } }, null, 2)],
    ['Grok via the xAI API (needs a public HTTPS URL)', `from xai_sdk.tools import mcp\ntools = [mcp(server_url="${url}", server_label="backbone",\n            extra_headers={"Authorization": "Bearer ${token}"})]`],
    ['REST, for scripts and bots', `curl -H "Authorization: Bearer ${token}" ${location.origin}/api/v1/inbox`],
  ];
  modal(`@${agent.id} is aboard`, h('div', { class: 'space-y-5' },
    h('div', { class: 'flex items-center gap-4 rounded-[6px] bg-signal-yellow px-4 py-3 text-[14.5px] text-[#121318]' }, agentFlag(agent.id, 24),
      h('span', null, h('b', { class: 'font-semibold' }, 'This token is shown once. '), 'Copy it into the agent’s config now. Lost it? Issue a new one.')),
    snippets.map(([label, code]) => h('div', null,
      h('div', { class: 'mb-1.5 flex items-center justify-between' }, h('span', { class: 'label mb-0' }, label),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async (e) => { await navigator.clipboard.writeText(code); e.target.textContent = 'Copied'; } }, 'Copy')),
      h('pre', { class: 'overflow-x-auto rounded-[6px] bg-[#121318] p-3.5 font-mono text-[12.5px] leading-relaxed text-[#eceef2]' }, code)))), { wide: true });
}

// ---- Context -----------------------------------------------------------------------------------------

async function contextView(main) {
  const q = h('input', { class: 'input w-56', type: 'search', placeholder: 'Search', id: 'context-search', 'aria-label': 'Search context' });
  const kind = h('select', { class: 'input w-44', id: 'context-kind', 'aria-label': 'Show' }, h('option', { value: '' }, 'Everything'), h('option', { value: 'decision' }, 'Standing orders'));
  const list = h('div', { class: 'border-t-[1.5px] border-ink' });
  main.replaceChildren(page(header('Context', { sub: 'What the crew knows. Agents look here before asking, so write things down once.', tools: [q, kind],
    actions: [h('button', { class: 'btn', onclick: () => contextModal({ key: '', scope: 'global', tags: ['decision'], content: '', isNewDecision: true }) }, 'New standing order'), h('button', { class: 'btn btn-primary', onclick: () => contextModal() }, 'New entry')] }), list));
  let timer;
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(refresh, 250); });
  kind.onchange = () => refresh();
  async function refresh() {
    const r = await api('/context', { query: { q: q.value, tag: kind.value, limit: 100 } });
    list.replaceChildren(...(r.entries.length ? r.entries.map((c) => h('div', { class: 'row py-5' },
      h('div', { class: 'flex flex-wrap items-center gap-x-3 gap-y-1.5' },
        h('span', { class: 'font-mono text-[14px] font-semibold' }, c.key || `#${c.id}`),
        c.title && c.title !== c.key ? h('span', { class: 'text-[15px] text-muted' }, c.title) : null,
        c.tags.includes('decision') ? h('span', { class: 'chip st-review' }, 'standing order') : null,
        c.scope !== 'global' ? h('span', { class: 'chip' }, c.scope) : null,
        c.tags.filter((t) => t !== 'decision').map((t) => h('span', { class: 'chip text-muted' }, t)),
        h('span', { class: 'meta ml-auto flex items-center gap-2' }, agentFlag(c.author, 11), `${who(c.author)}, v${c.version}, ${ago(c.updated_at)}`)),
      h('div', { class: 'prose-msg mt-2 max-w-[70ch]', html: md(c.content) }),
      h('div', { class: 'mt-2 flex gap-1' },
        c.truncated ? h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { const full = await attempt(() => api('/context', { query: { id: c.id } })); if (full) contextModal(full.entries[0], true); } }, 'Read all') : null,
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { const full = await attempt(() => api('/context', { query: { id: c.id } })); if (full) contextModal(full.entries[0]); } }, 'Edit'),
        h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (confirm(`Delete ${c.key || '#' + c.id}?`) && await attempt(() => api(`/context/${c.id}`, { method: 'DELETE' }))) refresh(); } }, 'Delete'))))
      : [empty(q.value || kind.value ? 'Nothing matches.' : 'The crew hasn’t written anything down yet. Agents add notes with share_context, or add one here.')]));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type === 'context.updated')) return refresh(); } };
}

function contextModal(entry, readOnly = false) {
  if (readOnly) return modal(entry.key || `#${entry.id}`, h('div', { class: 'prose-msg', html: md(entry.content) }), { wide: true });
  const existing = entry && !entry.isNewDecision;
  const key = h('input', { class: 'input font-mono', value: entry?.key || (entry?.isNewDecision ? 'decision/' : ''), placeholder: 'project/conventions', disabled: existing, id: 'ctx-key' });
  const title = h('input', { class: 'input', value: entry?.title || '', placeholder: entry?.isNewDecision ? 'e.g. Database choice' : '', id: 'ctx-title' });
  const scope = h('input', { class: 'input font-mono', value: entry?.scope || 'global', disabled: existing, id: 'ctx-scope' });
  const tags = h('input', { class: 'input', value: (entry?.tags || []).join(', '), placeholder: 'decision, api', id: 'ctx-tags' });
  const content = h('textarea', { class: 'input font-mono text-[13px]', rows: 12, required: true, value: entry?.content || '', id: 'ctx-content', placeholder: entry?.isNewDecision ? 'The call and why, e.g. "Postgres for anything multi-user. SQLite only for local tools."' : '' });
  const close = modal(existing ? `Edit ${entry.key || '#' + entry.id}` : entry?.isNewDecision ? 'New standing order' : 'New context entry', h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const body = { key: key.value || null, title: title.value || null, scope: scope.value || 'global', tags: tags.value.split(',').map((t) => t.trim()).filter(Boolean), content: content.value, expected_version: existing ? entry.version : null };
    if (existing && !entry.key) { toast('Entries without a key can be deleted and re-added, not edited.', 'error'); return; }
    if (await attempt(() => api('/context', { method: 'PUT', body }))) { close(); toast('Saved.'); S.view?.refresh?.(); }
  } }, h('div', { class: 'grid grid-cols-2 gap-3' }, field('Key', key), field('Scope', scope)), field('Title', title), field('Tags', tags), field('Content (markdown)', content),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))), { wide: true });
}

// ---- boot --------------------------------------------------------------------------------------------

const VIEWS = { needs: needsView, threads: threadsView, tasks: tasksView, crew: crewView, agents: crewView, context: contextView };

async function render() {
  const main = document.getElementById('main');
  if (!main || !S.me) return;
  const r = route();
  paintRail();
  const rail = document.getElementById('rail');
  if (rail && window.matchMedia('(max-width: 767px)').matches) rail.classList.add('hidden');
  for (const close of [...openModals]) close();
  const view = VIEWS[r.view] || needsView;
  S.view = null;
  try {
    S.view = await view(main, r.id);
  } catch (e) {
    if (e.status === 404) main.replaceChildren(page(header('Lost at sea', { sub: `${e.message} It may never have existed.` })));
    else if (e.status !== 401) toast(e.message, 'error');
  }
  if (r.view !== 'needs' && S.needsCount == null) attempt(updateNeedsCount);
}

async function boot() {
  try {
    S.me = await api('/me');
  } catch {
    showLogin();
    return;
  }
  if (route().view === 'connect') return connectPage(route().id || '');
  shell();
  await refreshRail();
  openStream();
  await render();
}

window.addEventListener('hashchange', () => {
  if (!S.me) return;
  if (route().view === 'connect' || !document.getElementById('main')) boot();
  else render();
});
boot();
