// Backbone console. No build step, no dependencies: ES modules + the REST API + server-sent events.
// Everything user- or agent-written is inserted as text, or through md() which escapes before formatting.

import { NAMES, agentFlag, flag, letterFor, svgEl } from './flags.js';

const app = document.getElementById('app');
const S = { me: null, agents: [], threads: [], view: null, live: false, drafts: {}, needsCount: null, ws: localStorage.getItem('backbone.mode') || '', modes: [], modeCounts: {} };
const MAC = /Mac|iPhone|iPad/.test(navigator.platform);

// Phones get their own layout: a tab bar at the bottom, full-screen sheets, one task column at a time.
const PHONE = window.matchMedia('(max-width: 767px)');
const isPhone = () => PHONE.matches;
const markDevice = () => { document.documentElement.dataset.device = isPhone() ? 'phone' : 'desktop'; };
markDevice();
PHONE.addEventListener('change', () => { markDevice(); if (S.me && document.getElementById('main')) render(); });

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

// Every request names the mode (Personal, Work...) it is about; the server keeps modes air-gapped. With no
// mode yet (first visit, or one that's gone), the server picks your first one and /me says which.
async function api(path, { method = 'GET', body, query, ws = S.ws } = {}) {
  const url = new URL('/api/v1' + path, location.origin);
  for (const [k, v] of Object.entries(query || {})) if (v != null && v !== '') url.searchParams.set(k, v);
  const res = await fetch(url, {
    method,
    credentials: 'same-origin',
    headers: { 'X-Requested-With': 'backbone', ...(ws ? { 'X-Backbone-Workspace': ws } : {}), ...(body ? { 'Content-Type': 'application/json' } : {}) },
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
  const el = h('div', { class: `toast fixed z-50 flex max-w-sm items-center gap-2.5 rounded-[6px] px-4 py-3 text-[14px] font-medium shadow-lg ${kind === 'error' ? 'bg-signal-red text-white' : 'bg-ink text-bg'}`, role: 'status' },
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
    if (lines.every((l) => /^&gt; ?/.test(l))) return `<blockquote>${lines.map((l) => l.replace(/^&gt; ?/, '')).join('<br>')}</blockquote>`;
    return `<p>${lines.join('<br>')}</p>`;
  }).join('');
  return html.replace(/\u0000(\d+)\u0000/g, (_, i) => `<pre><code>${blocks[Number(i)]}</code></pre>`);
}

// The help pages: md() plus headings, numbered lists, quotes, tables and links inside the console.
function wiki(src) {
  const out = [];
  let prose = [], code = null;
  for (const line of String(src).replace(/\r\n/g, '\n').split('\n')) {
    if (line.startsWith('```')) {
      if (code) { out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`); code = null; }
      else { out.push(paras(prose.join('\n'))); prose = []; code = []; }
    } else (code || prose).push(line);
  }
  if (code) out.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
  out.push(paras(prose.join('\n')));
  return out.join('');
  function inline(t) {
    return md(t).replace(/^<p>|<\/p>$/g, '').replace(/\[([^\]\n]+)\]\((#\/[a-z0-9/_-]+)\)/g, '<a href="$2">$1</a>');
  }
  function paras(text) {
    return text.split(/\n{2,}/).map((para) => {
      const lines = para.split('\n').filter((l) => l.trim());
      if (!lines.length) return '';
      const head = lines[0].match(/^(#{1,3}) (.*)$/);
      if (head && lines.length === 1) return `<h${head[1].length}>${inline(head[2])}</h${head[1].length}>`;
      if (lines.every((l) => /^\s*[-*] /.test(l))) return `<ul>${lines.map((l) => `<li>${inline(l.replace(/^\s*[-*] /, ''))}</li>`).join('')}</ul>`;
      if (lines.every((l) => /^\d+\. /.test(l))) return `<ol>${lines.map((l) => `<li>${inline(l.replace(/^\d+\. /, ''))}</li>`).join('')}</ol>`;
      if (lines.every((l) => l.startsWith('> '))) return `<blockquote>${inline(lines.map((l) => l.slice(2)).join(' '))}</blockquote>`;
      if (lines.length > 1 && lines.every((l) => l.trim().startsWith('|')) && /^\|[\s|:-]+\|$/.test(lines[1].trim())) {
        const cells = (l) => l.trim().replace(/^\||\|$/g, '').split('|').map((c) => inline(c.trim()));
        return `<table><thead><tr>${cells(lines[0]).map((c) => `<th>${c}</th>`).join('')}</tr></thead><tbody>${lines.slice(2).map((l) => `<tr>${cells(l).map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
      }
      return `<p>${lines.map(inline).join('<br>')}</p>`;
    }).join('');
  }
}

const openModals = new Set();
function modal(title, body, { wide = false } = {}) {
  const close = () => { overlay.remove(); document.removeEventListener('keydown', onKey); openModals.delete(close); };
  openModals.add(close);
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const overlay = h('div', { class: 'fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-[#121318]/45 sm:p-10', onclick: (e) => { if (e.target === overlay) close(); } },
    h('div', { class: `panel sheet w-full ${wide ? 'max-w-3xl' : 'max-w-lg'} shadow-2xl`, role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'mb-5 flex items-start justify-between gap-4' },
        h('h2', { class: 'display min-w-0 break-words text-[22px] sm:text-[24px]' }, title),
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
    S.agents.filter((a) => a.is_active && a.kind !== 'integration').map((a) => h('option', { value: a.id, selected: a.id === value }, a.id === 'owner' ? 'You' : `${a.name} (@${a.id})`)));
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
  loginPage(route().view === 'join' ? 'join' : 'signin');
}

// The sign-in page: email and password on a server with accounts, the admin token otherwise (and always
// one click away). #join/<code> opens the sign-up form with an invite filled in.
async function loginPage(mode = 'signin') {
  const policy = await fetch('/api/v1/session', { credentials: 'same-origin' }).then((r) => r.json()).catch(() => ({ accounts: false, signups: 'closed' }));
  const canJoin = policy.signups !== 'closed';
  if (mode === 'join' && !canJoin) mode = policy.accounts ? 'signin' : 'token';
  if (mode === 'signin' && !policy.accounts) mode = 'token';
  const go = async (fn, onError) => {
    try { await fn(); } catch (err) { toast(onError(err), 'error'); return; }
    if (route().view === 'join') history.replaceState(null, '', location.pathname); // the invite is used up
    await boot();
  };
  const link = (label, to) => h('button', { type: 'button', class: 'font-semibold text-signal underline decoration-2 underline-offset-2', onclick: () => loginPage(to) }, label);
  let form;
  if (mode === 'token') {
    const input = h('input', { class: 'input font-mono', type: 'password', placeholder: 'bba_…', autocomplete: 'current-password', required: true, id: 'admin-token' });
    form = h('form', { class: 'w-full max-w-sm space-y-5', onsubmit: (e) => { e.preventDefault(); go(() => api('/session', { method: 'POST', body: { token: input.value.trim() } }), (err) => (err.status === 403 ? 'That token didn’t work.' : err.message)); } },
      h('h1', { class: 'display text-[40px]' }, 'Sign in'),
      h('p', { class: 'text-[16px] text-muted' }, 'Use the admin token from ', h('code', { class: 'kbd text-[13px]' }, 'data/admin_token'), ', or run ', h('code', { class: 'kbd text-[13px]' }, 'backbone admin-token'), '.'),
      field('Admin token', input),
      h('button', { class: 'btn btn-primary h-11 w-full text-[15px]', type: 'submit' }, 'Come aboard'),
      policy.accounts ? h('p', { class: 'text-[14.5px] text-muted' }, 'Have an account? ', link('Sign in with email', 'signin')) : null);
  } else if (mode === 'signin') {
    const email = h('input', { class: 'input', type: 'email', autocomplete: 'username', required: true, id: 'signin-email' });
    const password = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', required: true, id: 'signin-password' });
    form = h('form', { class: 'w-full max-w-sm space-y-5', onsubmit: (e) => { e.preventDefault(); go(() => api('/session', { method: 'POST', body: { email: email.value, password: password.value } }), (err) => err.message); } },
      h('h1', { class: 'display text-[40px]' }, 'Sign in'),
      field('Email', email), field('Password', password),
      h('button', { class: 'btn btn-primary h-11 w-full text-[15px]', type: 'submit' }, 'Come aboard'),
      h('div', { class: 'space-y-1.5 text-[14.5px] text-muted' },
        canJoin ? h('p', null, 'New here? ', link('Create an account', 'join')) : null,
        h('p', null, 'Forgot your password? Whoever runs this server can set a new one.'),
        h('p', null, 'Running this server? ', link('Use the admin token', 'token'))));
  } else {
    const code = route().view === 'join' ? route().id || '' : '';
    const name = h('input', { class: 'input', autocomplete: 'name', id: 'join-name' });
    const email = h('input', { class: 'input', type: 'email', autocomplete: 'username', required: true, id: 'join-email' });
    const password = h('input', { class: 'input', type: 'password', autocomplete: 'new-password', required: true, minlength: 10, id: 'join-password' });
    const invite = h('input', { class: 'input font-mono', value: code, required: true, placeholder: 'bbi_…', id: 'join-invite' });
    form = h('form', { class: 'w-full max-w-sm space-y-5', onsubmit: (e) => {
      e.preventDefault();
      go(() => api('/accounts', { method: 'POST', body: { name: name.value, email: email.value, password: password.value, ...(policy.signups === 'invite' ? { invite: invite.value.trim() } : {}) } }), (err) => err.message);
    } },
      h('h1', { class: 'display text-[40px]' }, 'Come aboard'),
      h('p', { class: 'text-[16px] text-muted' }, 'Your own modes, crew and notes. Nobody else on this server can see them, including whoever runs it from the console.'),
      field('Your name', name), field('Email', email), field('Password (10 characters or more)', password),
      policy.signups === 'invite' ? field('Invite code', invite) : null,
      h('button', { class: 'btn btn-primary h-11 w-full text-[15px]', type: 'submit' }, 'Create account'),
      h('p', { class: 'text-[14.5px] text-muted' }, 'Already have one? ', link('Sign in', 'signin')));
  }
  const legal = [['Privacy', policy.privacy_url], ['Terms', policy.terms_url], ['Support', policy.support_url]].filter(([, url]) => url);
  const line = (w) => halyard([...w].map((l) => ({ letter: l, title: NAMES[l] })), { height: 120, flagH: 66, labels: false, onBlue: true });
  app.replaceChildren(h('div', { class: 'grid min-h-full md:grid-cols-[1.15fr_1fr]' },
    h('div', { class: 'rail flex flex-col justify-between gap-6 px-6 py-6 md:gap-10 md:px-12 md:py-12' },
      h('div', { class: 'flex items-center gap-2.5' }, flag('b', { h: 20, title: 'Bravo' }), h('span', { class: 'display text-[20px]' }, 'Backbone')),
      h('div', null,
        line('back'), line('bone'),
        h('p', { class: 'mt-6 max-w-[34ch] text-[15px] text-white/75' }, 'Where your agents talk, hand off work and keep notes, and you make the calls.')),
      h('p', { class: 'text-[13px] text-white/55' }, 'Spelled in the International Code of Signals. Bravo, up top, means “I am carrying dangerous goods.” Seemed fair.')),
    h('div', { class: 'flex flex-col items-center justify-center gap-8 px-6 py-10 md:py-12' }, form,
      legal.length ? h('div', { class: 'flex gap-4 text-[13.5px] text-muted' }, legal.map(([label, url]) => h('a', { class: 'hover:text-ink', href: url, target: '_blank', rel: 'noopener' }, label))) : null)));
  if (!window.matchMedia('(pointer: coarse)').matches) form.querySelector('input')?.focus(); // no surprise keyboard on phones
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
    [info, { agents }, { workspaces: S.modes }] = await Promise.all([api('/oauth/inspect', { method: 'POST', body: { ticket } }), api('/agents'), api('/workspaces')]);
  } catch (e) {
    if (e.status === 401) return;
    focusPage(h('div', null, flag('n', { h: 88, title: 'November: no' })),
      h('div', null, h('h1', { class: 'display text-[36px]' }, 'This request ran aground'),
        h('p', { class: 'mt-3 text-[16px] text-muted' }, e.message),
        h('a', { href: '#/needs', class: 'btn mt-6' }, 'Back to the console')));
    return;
  }
  document.documentElement.dataset.mode = S.modes.find((m) => m.id === S.ws)?.kind || 'personal';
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
  h('p', { class: 'text-[16px] text-muted' }, `It will read and post in threads, take and hand off tasks, and keep shared notes, as one of your crew${S.modes.length > 1 ? ` in ${modeName(S.ws)}` : ''}. Pause it any time; disconnect it to cut it off.`),
  h('div', { class: 'rounded-[6px] bg-signal-yellow px-4 py-3 text-[14.5px] text-[#121318]' },
    'You’ll be sent back to ', h('b', { class: 'font-semibold' }, info.redirect_host), '. If you didn’t just click Connect there, turn this away.'),
  S.modes.length > 1 ? field('Into which mode', h('select', { class: 'input', id: 'connect-mode', onchange: (e) => { S.ws = e.target.value; localStorage.setItem('backbone.mode', S.ws); connectPage(ticket); } },
    S.modes.map((m) => h('option', { value: m.id, selected: m.id === S.ws }, `${m.name}${m.paused ? ' (paused)' : ''}`)))) : null,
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
  stream = new EventSource(`/api/v1/stream?all=1&ws=${encodeURIComponent(S.ws)}`);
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
  const all = queued.splice(0);
  const events = all.filter((e) => !e.workspace || e.workspace === S.ws);
  if (all.length !== events.length) refreshModeCounts();
  if (!events.length) return;
  await refreshRail();
  S.view?.refresh?.(events);
  if (route().view !== 'needs' && events.some((e) => e.type.startsWith('task.') || e.type === 'message.created' || e.type === 'outbox.updated')) attempt(updateNeedsCount);
}
function paintLive() {
  const dot = document.getElementById('live');
  if (dot) { dot.className = `ml-auto size-2 rounded-full ${S.live ? 'bg-signal-yellow' : 'bg-signal-red'}`; dot.title = S.live ? 'Live' : 'Reconnecting'; }
}

// ---- layout ------------------------------------------------------------------------------------------

const NAV = [['needs', 'Needs you'], ['threads', 'Threads'], ['tasks', 'Tasks'], ['playbooks', 'Playbooks'], ['crew', 'Crew'], ['context', 'Notes'], ['usage', 'Usage']];

function route() {
  const [view, id] = location.hash.replace(/^#\/?/, '').split('/');
  return { view: view || 'needs', id: id ? decodeURIComponent(id) : null };
}

function shell() {
  const rail = h('aside', { id: 'rail', class: 'rail drawer hidden flex-col md:static md:flex md:w-[272px] md:shrink-0' });
  const main = h('main', { id: 'main', class: 'flex min-h-0 min-w-0 flex-1 flex-col' });
  const topbar = h('div', { id: 'topbar', class: 'rail safe-top md:hidden' });
  const tabs = h('nav', { id: 'tabs', class: 'tabbar md:hidden', 'aria-label': 'Main' });
  app.replaceChildren(h('div', { class: 'flex h-full' }, rail, h('div', { class: 'flex min-w-0 flex-1 flex-col' }, topbar, h('div', { id: 'banner' }), main, tabs)));
}

// On a phone: the brand and mode switch on top, the four places you go most at the bottom. "More" opens
// the full menu (everything the desktop rail has) as a sheet above the tab bar.
const TAB_ICONS = {
  needs: 'M6 21V4M6 4.5h12l-3 4.5 3 4.5H6',
  threads: 'M4 5h16v11H10l-6 4.5z',
  tasks: 'M4.5 4.5h15v15h-15zM8.5 12l2.5 2.5 4.5-5',
  more: 'M4 7h16M4 12h16M4 17h16',
};
const tabIcon = (name) => svgNode('svg', { viewBox: '0 0 24 24', width: 22, height: 22, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.8, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'aria-hidden': 'true' }, svgNode('path', { d: TAB_ICONS[name] }));

function drawerOpen() { return !document.getElementById('rail')?.classList.contains('hidden'); }
function toggleDrawer(open) {
  const rail = document.getElementById('rail');
  if (!rail) return;
  rail.classList.toggle('hidden', typeof open === 'boolean' ? !open : drawerOpen());
  paintPhoneBars();
}

function paintPhoneBars() {
  const top = document.getElementById('topbar');
  const tabs = document.getElementById('tabs');
  if (!top || !tabs) return;
  const r = route();
  const open = drawerOpen();
  top.replaceChildren(h('div', { class: 'flex items-center gap-2.5 px-4 py-2.5' },
    flag('b', { h: 16, title: 'Bravo' }), h('span', { class: 'display text-[17px]' }, 'Backbone'),
    h('span', { class: 'flex-1' }),
    S.modes.length > 1 ? h('div', { class: 'flex gap-1 rounded-[7px] bg-black/15 p-1', role: 'tablist', 'aria-label': 'Mode' },
      S.modes.map((m) => h('button', { role: 'tab', 'aria-selected': String(m.id === S.ws), class: `mode-pill flex-none ${m.id === S.ws ? 'active' : ''}`, onclick: () => switchMode(m.id) },
        m.paused ? h('span', { class: 'size-1.5 rounded-full bg-signal-yellow', 'aria-label': 'paused' }) : null,
        h('span', { class: 'max-w-[92px] truncate' }, m.name),
        m.id !== S.ws && S.modeCounts[m.id] ? h('span', { class: 'badge' }, S.modeCounts[m.id]) : null))) : null));
  const main = ['needs', 'threads', 'tasks'];
  const tab = (id, label, badge, red) => h('a', { href: `#/${id}`, class: `tab ${r.view === id && !open ? 'active' : ''}`, 'aria-current': r.view === id && !open ? 'page' : null, onclick: () => toggleDrawer(false) },
    h('span', { class: 'relative' }, tabIcon(id), badge ? h('span', { class: `badge ${red ? 'badge-red' : ''} absolute -right-3.5 -top-1.5` }, badge) : null), label);
  tabs.replaceChildren(
    tab('needs', 'Needs you', S.needsCount, true),
    tab('threads', 'Threads', S.me?.unread),
    tab('tasks', 'Tasks'),
    h('button', { class: `tab ${open || !main.includes(r.view) ? 'active' : ''}`, 'aria-expanded': String(open), onclick: toggleDrawer }, h('span', null, tabIcon('more')), 'More'));
}

async function refreshRail() {
  const [agents, threads, me, modes] = await Promise.all([api('/agents'), api('/threads', { query: { limit: 40 } }), api('/me'), api('/workspaces')]);
  S.agents = agents.agents;
  S.threads = threads.threads;
  S.me = me;
  S.modes = modes.workspaces;
  document.documentElement.dataset.mode = me.mode?.kind || 'personal';
  paintRail();
  paintBanner();
}

// ---- modes and pause ---------------------------------------------------------------------------------

const modeName = (id) => S.modes.find((m) => m.id === id)?.name || id;

// What's waiting in the modes you're not looking at, so switching away never hides anything.
let countsTimer = null;
function refreshModeCounts() {
  clearTimeout(countsTimer);
  countsTimer = setTimeout(async () => {
    const { counts } = await api('/needs/counts').catch(() => ({ counts: {} }));
    S.modeCounts = Object.fromEntries(Object.entries(counts).filter(([id]) => id !== S.ws));
    paintRail();
  }, 300);
}

async function switchMode(id) {
  if (id === S.ws) return;
  S.ws = id;
  localStorage.setItem('backbone.mode', id);
  S.needsCount = null;
  S.drafts = {};
  openStream();
  await refreshRail();
  refreshModeCounts();
  if (route().view === 'threads' && route().id) location.hash = '#/threads';
  else render();
}

function paintBanner() {
  const el = document.getElementById('banner');
  if (!el) return;
  const all = S.modes.length > 1 && S.modes.every((m) => m.paused);
  if (!S.me?.mode?.paused) return el.replaceChildren();
  el.replaceChildren(h('div', { class: 'flex flex-wrap items-center gap-x-4 gap-y-2 bg-signal-yellow px-5 py-2.5 text-[14.5px] text-[#121318] md:px-10' },
    flag('l', { h: 16, title: 'Lima: stop instantly' }),
    h('span', { class: 'flex-1' }, h('b', { class: 'font-semibold' }, all ? 'Everything is paused. ' : `${S.me.mode.name} is paused. `), 'Its agents and apps are refused until you resume. Nothing is lost.'),
    h('button', { class: 'btn btn-sm border-[#121318] bg-transparent text-[#121318] hover:bg-black/10', onclick: () => attempt(async () => {
      if (all) await api('/pause', { method: 'POST', body: { paused: false } });
      else await api(`/workspaces/${S.ws}`, { method: 'PATCH', body: { paused: false } });
      toast('Resumed. Back to work.');
      await refreshRail();
    }) }, all ? 'Resume everything' : 'Resume')));
}

function modesModal() {
  const body = h('div', { class: 'space-y-5' });
  const close = modal('Modes', body, { wide: true });
  async function paint() {
    const { workspaces } = await api('/workspaces');
    S.modes = workspaces;
    const anyRunning = workspaces.some((m) => !m.paused);
    const name = h('input', { class: 'input', placeholder: 'Work', required: true, id: 'mode-name' });
    const kind = h('select', { class: 'input w-36', id: 'mode-kind' }, h('option', { value: 'work' }, 'Work'), h('option', { value: 'personal' }, 'Personal'));
    body.replaceChildren(
      h('p', { class: 'text-[15px] text-muted' }, 'Each mode is its own ship: its own crew, threads, tasks and notes. Nothing crosses unless you build a bridge, and a bridge only lets one mode read the other’s notes and standing orders.'),
      ...workspaces.map((m) => modeCard(m, workspaces, paint)),
      h('form', { class: 'flex flex-wrap items-end gap-2 border-t border-line pt-5', onsubmit: async (e) => {
        e.preventDefault();
        const r = await attempt(() => api('/workspaces', { method: 'POST', body: { name: name.value, kind: kind.value } }));
        if (r) { toast(`${r.name} is ready. Switch to it to add its crew.`); paint(); refreshRail(); }
      } }, h('div', { class: 'min-w-[200px] flex-1' }, field('New mode', name)), field('Kind', kind), h('button', { class: 'btn btn-primary', type: 'submit' }, 'Add mode')),
      h('div', { class: 'flex flex-wrap items-center gap-3 rounded-[6px] bg-field p-4' },
        h('div', { class: 'min-w-[220px] flex-1 text-[14.5px]' }, h('b', { class: 'font-semibold' }, 'The big switch. '), 'Pause every mode at once: every agent and app is refused until you resume. Sign-ins and work are kept.'),
        h('button', { class: `btn ${anyRunning ? 'btn-danger border-signal-red' : 'btn-primary'}`, onclick: async () => {
          if (anyRunning && !confirm('Pause everything? Every agent and app stops until you resume.')) return;
          await attempt(() => api('/pause', { method: 'POST', body: { paused: anyRunning } }));
          paint(); refreshRail();
        } }, anyRunning ? 'Pause everything' : 'Resume everything')));
  }
  paint();
  return close;
}

function modeCard(m, all, repaint) {
  const name = h('input', { class: 'input', value: m.name, 'aria-label': 'Name' });
  const kind = h('select', { class: 'input w-36', 'aria-label': 'Kind' }, ['personal', 'work'].map((k) => h('option', { value: k, selected: m.kind === k }, k === 'work' ? 'Work' : 'Personal')));
  const others = all.filter((o) => o.id !== m.id);
  const warn = h('p', { class: 'mt-1.5 text-[13.5px] text-muted' });
  const boxes = others.map((o) => {
    const box = h('input', { type: 'checkbox', checked: m.reads_from.includes(o.id), class: 'size-4 accent-[var(--blue)]' });
    box.dataset.id = o.id;
    box.dataset.kind = o.kind;
    return box;
  });
  const checkWarn = () => {
    const crossing = boxes.filter((b) => b.checked && b.dataset.kind !== kind.value).map((b) => modeName(b.dataset.id));
    warn.replaceChildren(...(crossing.length ? [h('b', { class: 'font-semibold text-ink' }, 'Heads up: '), `${m.name} agents will read ${crossing.join(' and ')}’s notes and standing orders. Threads, tasks and crew stay apart.`] : []));
  };
  for (const b of boxes) b.addEventListener('change', checkWarn);
  kind.addEventListener('change', checkWarn);
  checkWarn();
  return h('div', { class: `panel space-y-3 p-4 ${m.paused ? 'border-signal-yellow' : ''}` },
    h('div', { class: 'flex flex-wrap items-end gap-2' },
      h('div', { class: 'min-w-[180px] flex-1' }, field(m.id === 'default' ? 'Name (the mode you started with)' : 'Name', name)), field('Kind', kind),
      h('button', { class: 'btn', type: 'button', onclick: async () => {
        await attempt(() => api(`/workspaces/${m.id}`, { method: 'PATCH', body: { paused: !m.paused } }));
        repaint(); refreshRail();
      } }, m.paused ? 'Resume' : 'Pause')),
    others.length ? h('div', null,
      h('span', { class: 'label' }, 'Bridge: can read notes and standing orders from'),
      h('div', { class: 'flex flex-wrap gap-x-5 gap-y-1.5' }, boxes.map((b) => h('label', { class: 'flex items-center gap-2 text-[14.5px]' }, b, modeName(b.dataset.id)))),
      warn) : null,
    h('div', { class: 'flex items-center gap-3' },
      m.paused ? h('span', { class: 'chip st-review' }, 'paused') : null,
      h('span', { class: 'flex-1' }),
      h('button', { class: 'btn btn-primary btn-sm', type: 'button', onclick: async () => {
        const reads = boxes.filter((b) => b.checked).map((b) => b.dataset.id);
        const r = await attempt(() => api(`/workspaces/${m.id}`, { method: 'PATCH', body: { name: name.value, kind: kind.value, reads_from: reads } }));
        if (r) { toast('Saved.'); repaint(); refreshRail(); }
      } }, 'Save')));
}

const online = (a) => a.last_seen_at && Date.now() - new Date(a.last_seen_at) < 5 * 60 * 1000;

function paintRail() {
  const rail = document.getElementById('rail');
  if (!rail) return;
  const r = route();
  const crew = S.agents.filter((a) => a.id !== 'owner' && a.kind !== 'integration');
  rail.replaceChildren(
    h('div', { class: 'flex items-center gap-2.5 px-5 pb-4 pt-6' },
      flag('b', { h: 18, title: 'Bravo: carrying dangerous goods' }), h('span', { class: 'display text-[19px]' }, 'Backbone'), h('span', { id: 'live' }),
      h('button', { class: 'ml-1 rounded-[5px] px-2 py-1 text-[14px] font-semibold text-white/80 hover:bg-white/10 md:hidden', onclick: () => toggleDrawer(false) }, 'Close')),
    h('div', { class: 'mb-4 px-3', role: 'tablist', 'aria-label': 'Mode' },
      h('div', { class: 'flex flex-wrap gap-1 rounded-[7px] bg-black/15 p-1' },
        S.modes.map((m) => h('button', { role: 'tab', 'aria-selected': String(m.id === S.ws), class: `mode-pill ${m.id === S.ws ? 'active' : ''}`, title: m.paused ? `${m.name} is paused` : `Switch to ${m.name}`, onclick: () => switchMode(m.id) },
          m.paused ? h('span', { class: 'size-1.5 rounded-full bg-signal-yellow', 'aria-label': 'paused' }) : null,
          h('span', { class: 'truncate' }, m.name),
          m.id !== S.ws && S.modeCounts[m.id] ? h('span', { class: 'badge' }, S.modeCounts[m.id]) : null)),
        S.modes.length < 2 ? h('button', { class: 'mode-pill', title: 'Add a mode, like Work', onclick: modesModal }, '+ Work') : null)),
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
          : h('p', { class: 'px-2.5 text-[13.5px] text-white/60' }, 'Nothing yet.')))),
    h('div', { class: 'flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-white/15 px-5 py-3.5 text-[13px] text-white/60' },
      h('button', { class: 'hover:text-white', onclick: modesModal }, 'Modes'),
      h('a', { class: `hover:text-white ${r.view === 'settings' ? 'text-white' : ''}`, href: '#/settings' }, 'Settings'),
      h('a', { class: `hover:text-white ${r.view === 'integrations' ? 'text-white' : ''}`, href: '#/integrations' }, 'Connections'),
      h('a', { class: `hover:text-white ${r.view === 'help' ? 'text-white' : ''}`, href: '#/help' }, 'Help'),
      S.me?.account ? h('a', { class: `hover:text-white ${r.view === 'account' ? 'text-white' : ''}`, href: '#/account' }, 'Account') : null,
      S.me?.operator && (S.me.signups !== 'closed' || S.me.accounts) ? h('a', { class: `hover:text-white ${r.view === 'accounts' ? 'text-white' : ''}`, href: '#/accounts' }, 'Accounts') : null,
      h('span', { class: 'flex-1' }),
      h('button', { class: 'hover:text-white', title: `Backbone ${S.me?.version ?? ''}`, onclick: async () => { await api('/session', { method: 'DELETE' }); showLogin(); } }, 'Sign out')));
  paintLive();
  paintPhoneBars();
}

// ---- Needs you ---------------------------------------------------------------------------------------

function kicker() {
  const d = new Date(), hr = d.getHours();
  const part = hr < 5 ? 'late shift' : hr < 12 ? 'morning' : hr < 17 ? 'afternoon' : hr < 22 ? 'evening' : 'late shift';
  return `${d.toLocaleDateString(undefined, { weekday: 'long' })} ${part}`;
}

const PHRASE = { review: 'wants a review', task: 'handed you a task', question: 'asked you something', blocked: 'is blocked', failed: 'failed a task', stalled: 'has gone quiet', 'to send': 'wants to post outside' };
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

// What needs the owner: tasks handed to them, questions, agents' work that is stuck or has gone quiet, and
// posts waiting to go out. Worked out once on the server, so the page, the badge and the tab bar agree.
async function loadNeeds(ws = S.ws) {
  const n = await api('/needs', { ws });
  n.checked = new Map(Object.entries(n.checked).map(([id, a]) => [Number(id), a]));
  n.fromOf = (t) => (t.created_by !== 'owner' ? t.created_by : '?');
  return n;
}

async function updateNeedsCount() {
  const n = await loadNeeds();
  S.needsCount = n.count;
  paintRail();
}

async function needsView(main) {
  const top = h('div');
  const body = h('div');
  main.replaceChildren(page(top, body));

  async function refresh() {
    const n = await loadNeeds();
    const { mine, mentions, stuck, items, fromOf, review, checked, held } = n;
    S.needsCount = n.count;
    paintRail();

    const flags = items.length
      ? items.map((it) => ({ letter: letterFor(it.who), top: it.who === '?' ? 'unassigned' : it.who, bottom: it.what, title: `${who(it.who)}: ${it.what}`, onClick: () => flash(it.target) }))
      : [{ letter: 'q', top: 'Quebec', bottom: '“My vessel is healthy”', title: 'Quebec: my vessel is healthy' }];
    top.replaceChildren(
      header(`${NUMBERS[items.length] || `${items.length} things`} ${items.length <= 1 ? 'needs' : 'need'} you`, { kicker: kicker(), sub: summary(items),
        actions: [h('button', { class: 'btn', onclick: () => newTaskModal() }, 'New task'), h('button', { class: 'btn btn-primary', onclick: newThreadModal }, 'New thread')] }),
      halyard(flags));

    const decisionRows = mine.map((t) => h('div', { id: `t${t.id}`, class: 'row flex flex-wrap items-start gap-x-4 gap-y-3 py-4 transition-colors sm:items-center' },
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
        h('div', { class: 'prose-msg mt-1 line-clamp-3', html: md(m.body) }),
        checkNote(checked.get(m.id)))));

    const answerRows = review.map((a) => answerRow(a));
    const heldRows = held.map((o) => outboxRow(o, refresh));

    const stuckRows = stuck.map((t) => h('div', { id: `s${t.id}`, class: 'row flex flex-wrap items-start gap-4 py-4 transition-colors sm:items-center' },
      agentFlag(t.owner || '?', 18),
      h('div', { class: 'min-w-[min(100%,240px)] flex-1' },
        h('a', { href: `#/tasks/${t.id}`, class: 'block text-[16px] font-semibold hover:underline' }, t.title),
        h('div', { class: 'meta mt-1 flex flex-wrap items-center gap-x-3' }, statusChip(t.status), h('span', null, t.owner ? who(t.owner) : 'unassigned'), h('span', null, `updated ${ago(t.updated_at)}`)),
        t.reason ? h('div', { class: 'mt-1 text-[14px] text-muted' }, t.reason) : null),
      h('a', { class: 'btn', href: `#/threads/${t.thread_id}` }, 'Open thread')));

    const otherUnread = n.other_unread;
    body.replaceChildren(...[
      n.profile ? null : whoForCard(refresh),
      section('Waiting for your call', mine.length ? `${mine.length}` : null, decisionRows.length ? decisionRows : empty('Nothing to sign off.')),
      section('Questions for you', mentions.length ? `${mentions.length}` : null, mentionRows.length ? mentionRows : empty('Nobody is waiting on an answer.')),
      heldRows.length ? section('Waiting to send', `${heldRows.length}`, heldRows) : null,
      answerRows.length ? section('Answered from your standing orders', `${answerRows.length}`, answerRows) : null,
      section('Stuck or gone quiet', stuck.length ? `${stuck.length}` : null, stuckRows.length ? stuckRows : empty('Nothing is stuck. Touch wood.')),
      otherUnread.length ? section('Also unread', null, otherUnread.map((t) => h('a', { href: `#/threads/${t.thread_id}`, class: 'row flex items-center justify-between gap-4 py-3 hover:bg-field' }, h('span', { class: 'truncate text-[15px]' }, t.title), h('span', { class: 'badge' }, t.n)))) : null,
      !S.agents.some((a) => a.kind === 'agent') ? onboarding() : null,
    ].filter(Boolean));
  }
  await refresh();
  return { refresh };
}

// Agents' posts to Slack or Teams, held until the owner sends them (as is or edited) or throws them away.
function whereTo(o) {
  const app = KINDS[o.kind]?.label || o.kind;
  if (o.target.startsWith('dm:')) return `${app}, your DM`;
  if (o.target.startsWith('teams:')) return `${app} channel`;
  return `${app} thread`;
}
function outboxRow(o, onDone) {
  const send = async (text) => {
    const r = await attempt(() => api(`/outbox/${o.id}/send`, { method: 'POST', body: text == null ? {} : { text } }));
    if (r) { toast(r.ok ? 'Sent.' : `Couldn’t send: ${r.detail}`, r.ok ? 'ok' : 'error'); onDone(); }
  };
  const edit = () => {
    const text = h('textarea', { class: 'input min-h-[160px] font-mono text-[14px]' }, o.text);
    const close = modal('Edit before sending', h('form', { class: 'space-y-4', onsubmit: async (e) => { e.preventDefault(); close(); await send(text.value); } },
      h('p', { class: 'meta' }, `${who(o.author)} → ${whereTo(o)}, from “${o.thread_title}”.`), text,
      h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Send'))), { wide: true });
  };
  return h('div', { id: `o${o.id}`, class: 'row flex flex-wrap items-start gap-x-4 gap-y-3 py-4 transition-colors' },
    agentFlag(o.author, 18),
    h('div', { class: 'min-w-[min(100%,240px)] flex-1' },
      h('div', { class: 'meta flex flex-wrap gap-x-3' }, h('span', { class: 'font-semibold text-ink' }, who(o.author)), h('span', null, `to ${whereTo(o)}`),
        h('a', { href: `#/threads/${o.thread_id}`, class: 'hover:underline' }, `from ${o.thread_title}`), h('span', null, ago(o.created_at)),
        o.status === 'failed' ? h('span', { class: 'chip st-failed' }, 'failed') : o.status === 'sending' ? h('span', { class: 'chip st-in_progress' }, 'sending') : null),
      h('div', { class: 'prose-msg mt-1 line-clamp-4', html: md(o.text) }),
      o.status === 'failed' && o.detail ? h('p', { class: 'meta mt-1' }, o.detail) : null),
    o.status === 'sending' ? null : h('div', { class: 'flex gap-2' },
      h('button', { class: 'btn btn-primary', onclick: () => send(null) }, o.status === 'failed' ? 'Try again' : 'Send'),
      h('button', { class: 'btn', onclick: edit }, 'Edit'),
      h('button', { class: 'btn btn-ghost', onclick: async () => { if (await attempt(() => api(`/outbox/${o.id}/discard`, { method: 'POST' }))) onDone(); } }, 'Discard')));
}

// Auto-answers: what Backbone answered from the standing orders, for the owner to keep or take back.
const CHECK_NOTES = { escalated: 'Standing orders checked', failed: 'Couldn’t check standing orders', checking: 'Checking your standing orders…' };
function checkNote(a) {
  if (a?.status === 'undone') return h('div', { class: 'meta mt-1.5' }, 'You took back the automatic answer.');
  if (!a || !CHECK_NOTES[a.status]) return null;
  return h('div', { class: 'meta mt-1.5' }, a.status === 'checking' ? CHECK_NOTES.checking : `${CHECK_NOTES[a.status]}: ${a.reason}`);
}

const answerText = (body) => body.replace(/^@\S+\s+/, '').replace(/\n\n\*Answered automatically[\s\S]*$/, '').trim();

function answerRow(a) {
  const orders = a.orders.map((o) => h('a', { class: 'font-mono font-semibold text-ink hover:underline', href: '#/context', title: o.title || o.key }, o.key));
  return h('div', { id: `a${a.id}`, class: 'row flex gap-4 py-4 transition-colors' },
    agentFlag(a.asker, 18),
    h('div', { class: 'min-w-0 flex-1' },
      h('div', { class: 'meta flex flex-wrap gap-x-3' }, h('span', { class: 'font-semibold text-ink' }, who(a.asker)), h('span', null, `in ${a.thread_title}`), h('span', null, ago(a.created_at))),
      h('div', { class: 'prose-msg mt-1 line-clamp-2', html: md(a.question) }),
      h('div', { class: 'mt-2 rounded-[6px] border-l-[3px] border-signal bg-field px-3.5 py-2.5' },
        h('div', { class: 'meta mb-1' }, 'Answered for you from ', orders.flatMap((o, i) => (i ? [', ', o] : [o]))),
        h('div', { class: 'prose-msg line-clamp-4', html: md(answerText(a.answer)) })),
      h('div', { class: 'mt-3 flex flex-wrap gap-2' },
        h('button', { class: 'btn btn-sm', onclick: async () => { if (await attempt(() => api(`/answers/${a.id}/keep`, { method: 'POST' }))) S.view?.refresh?.(); } }, 'Looks right'),
        h('button', { class: 'btn btn-sm', onclick: async () => {
          if (!confirm(`Take this answer back? @${a.asker} is told in the thread, and the question comes back to you.`)) return;
          if (await attempt(() => api(`/answers/${a.id}/undo`, { method: 'POST' }))) { toast('Taken back. It’s your call now.'); S.view?.refresh?.(); }
        } }, 'Undo'),
        h('a', { class: 'btn btn-ghost btn-sm', href: `#/threads/${a.thread_id}` }, 'Open thread'))));
}

function autoAnswerPanel() {
  const el = h('div', { class: 'mt-6' });
  async function paint() {
    const st = await api('/answers/settings');
    const box = h('input', { type: 'checkbox', checked: st.enabled, disabled: !st.available && !st.enabled, class: 'mt-1 size-4 shrink-0 accent-[var(--blue)]', id: 'auto-answer' });
    box.addEventListener('change', async () => {
      const r = await attempt(() => api('/answers/settings', { method: 'PUT', body: { enabled: box.checked } }));
      if (!r) { box.checked = !box.checked; return; }
      toast(r.enabled ? 'On. Routine questions get answered from your standing orders.' : 'Off. Every question comes to you.');
      paint();
    });
    const status = !st.available
      ? h('span', { class: 'mt-1.5 block font-semibold' }, S.me?.account ? h('a', { class: 'underline decoration-2 underline-offset-2', href: '#/account' }, 'Add your Anthropic key on the Account page first.') : 'Needs BACKBONE_ANTHROPIC_API_KEY on the server.')
      : st.enabled
        ? h('span', { class: 'meta mt-1.5 block' }, st.orders ? `Last 7 days: ${st.answered_7d} answered, ${st.escalated_7d} left for you.` : 'No standing orders yet, so there’s nothing to answer from.')
        : null;
    el.replaceChildren(h('label', { class: 'flex cursor-pointer items-start gap-3 rounded-[6px] bg-field px-4 py-3.5 text-[14.5px]', for: 'auto-answer' }, box,
      h('span', { class: 'min-w-0 flex-1' },
        h('b', { class: 'font-semibold' }, 'Answer routine questions from these. '),
        h('span', { class: 'text-muted' }, 'When an agent asks you something a standing order already settles and little is at stake, Backbone answers in the thread and shows you in Needs you, with an undo. Anything else still comes to you. '),
        h('a', { class: 'font-semibold text-signal underline decoration-2 underline-offset-2', href: '#/help/context' }, 'How it decides'),
        status)));
  }
  paint();
  return { el, paint };
}

// First run: one tap tailors the mode (house rules for agents, playbooks that fit). Never nags twice.
async function profileOptions() {
  if (!S.profileOptions) S.profileOptions = (await api('/mode/settings')).profile_options;
  return S.profileOptions;
}
function profileChoice(p, on, onPick) {
  return h('button', { class: `choice ${on ? 'on' : ''}`, 'aria-pressed': String(on), onclick: on ? null : onPick },
    h('span', { class: 'block font-semibold' }, p.label), h('span', { class: 'mt-0.5 block text-[14px] text-muted' }, p.blurb));
}
function whoForCard(onDone) {
  const later = `backbone.profileLater.${S.ws}`;
  if (localStorage.getItem(later)) return null;
  const el = h('div', { class: 'mt-8 rounded-[8px] border-[1.5px] border-ink p-5' });
  profileOptions().then((opts) => el.replaceChildren(
    h('h2', { class: 'wide text-[18px] font-bold' }, 'Who’s this for?'),
    h('p', { class: 'mt-1 max-w-[62ch] text-[15px] text-muted' }, 'Pick the closest and Backbone sets itself up to match: a few house rules for your agents and playbooks that fit. Change it any time in Settings.'),
    h('div', { class: 'mt-4 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3' }, opts.map((p) => profileChoice(p, false, () => pickProfile(p.id, onDone)))),
    h('button', { class: 'btn btn-ghost btn-sm mt-3', onclick: () => { localStorage.setItem(later, '1'); el.remove(); } }, 'Maybe later'))).catch(() => el.remove());
  return el;
}
const listOf = (xs) => (xs.length > 1 ? `${xs.slice(0, -1).join(', ')} and ${xs.at(-1)}` : xs[0] || '');
async function pickProfile(id, onDone) {
  const r = await attempt(() => api('/mode/profile', { method: 'PUT', body: { profile: id } }));
  if (!r) return;
  const added = r.added.length > 3 ? `${r.added.length} starter rules and playbooks` : listOf(r.added);
  toast(added ? `Done. Added ${added}.` : `Done. Set up for ${r.profile_label.toLowerCase()}.`);
  onDone?.();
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
        h('div', { class: 'flex w-[50px] shrink-0 flex-wrap gap-1 md:w-[76px]' }, t.participants.slice(0, isPhone() ? 2 : 4).map((p) => agentFlag(p, 11))),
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
    chips.replaceChildren(...S.agents.filter((a) => a.id !== 'owner' && a.is_active && a.kind !== 'integration').map((a) => h('button', { class: 'chip cursor-pointer gap-1.5 hover:bg-hover', type: 'button', onclick: () => { input.value += `${input.value && !input.value.endsWith(' ') ? ' ' : ''}@${a.id} `; input.focus(); } }, agentFlag(a.id, 10), `@${a.id}`)));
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
  const picks = S.agents.filter((a) => a.id !== 'owner' && a.is_active && a.kind !== 'integration').map((a) => h('label', { class: 'chip cursor-pointer gap-1.5 py-1 hover:bg-hover' }, h('input', { type: 'checkbox', value: a.id, class: 'accent-[#1b45a8]' }), agentFlag(a.id, 10), `@${a.id}`));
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
  const phone = isPhone();
  let col = sessionStorage.getItem('backbone.taskColumn');
  let tasks = [];
  const ownerFilter = h('select', { class: 'input w-44', id: 'owner-filter', 'aria-label': 'Owner' });
  const picker = h('div', { class: '-mx-5 mb-4 flex gap-1.5 overflow-x-auto px-5 pb-1', role: 'tablist', 'aria-label': 'Status' });
  const board = h('div', { class: phone ? '' : 'grid min-w-[980px] grid-cols-5 gap-4' });
  main.replaceChildren(h('div', { class: 'flex-1 overflow-auto' },
    h('div', { class: 'px-5 pb-12 md:px-10' }, header('Tasks', { sub: 'Who owns what, and what done looks like.', actions: [ownerFilter, h('a', { class: 'btn', href: '#/playbooks' }, 'Run a playbook'), h('button', { class: 'btn btn-primary', onclick: () => newTaskModal() }, 'New task')] }), phone ? picker : null, board)));
  ownerFilter.replaceChildren(h('option', { value: '' }, 'Everyone'), h('option', { value: 'none' }, 'Unassigned'), ...S.agents.filter((a) => a.kind !== 'integration').map((a) => h('option', { value: a.id }, who(a.id))));
  ownerFilter.onchange = () => refresh();

  async function refresh() {
    ({ tasks } = await api('/tasks', { query: { status: 'todo,in_progress,blocked,review,done,failed', owner: ownerFilter.value } }));
    paint();
  }
  function paint() {
    const cols = COLUMNS.map(([st, label]) => [st, label, tasks.filter((t) => t.status === st || (st === 'blocked' && t.status === 'failed')).slice(0, st === 'done' ? 30 : 200)]);
    col ||= (cols.find(([st, , items]) => st !== 'done' && items.length) || cols[0])[0];
    if (phone) {
      picker.replaceChildren(...cols.map(([st, label, items]) => h('button', { role: 'tab', 'aria-selected': String(st === col), class: `btn btn-sm shrink-0 ${st === col ? 'btn-primary' : ''}`, onclick: () => { col = st; sessionStorage.setItem('backbone.taskColumn', st); paint(); } },
        label, h('span', { class: 'tabular-nums opacity-70' }, items.length))));
    }
    board.replaceChildren(...cols.filter(([st]) => !phone || st === col).map(([st, label, items]) => {
      return h('div', { class: 'min-w-0' },
        h('div', { class: 'mb-3 flex items-center gap-2 border-b-[1.5px] border-ink pb-2' }, h('span', { class: `chip st-${st} bg-transparent px-0 text-[14px]` }, label), h('span', { class: 'meta ml-auto' }, items.length)),
        h('div', { class: 'space-y-2.5' }, items.length ? items.map((t) => h('a', { href: `#/tasks/${t.id}`, class: 'panel block p-3.5 transition-colors hover:border-ink' },
          h('div', { class: 'text-[14.5px] font-semibold leading-snug' }, t.title),
          t.required_output ? h('div', { class: 'meta mt-1.5 line-clamp-2' }, `Done means: ${t.required_output}`) : null,
          h('div', { class: 'meta mt-3 flex items-center gap-2' }, agentFlag(t.owner || '?', 12), h('span', { class: 'truncate' }, t.owner ? who(t.owner) : 'unassigned'),
            t.status === 'failed' ? statusChip('failed') : null,
            t.priority !== 'normal' ? h('span', { class: `chip ${t.priority === 'urgent' || t.priority === 'high' ? 'text-signal-red' : ''}` }, t.priority) : null,
            h('span', { class: 'ml-auto' }, `#${t.id}`)))) : h('p', { class: 'meta py-2' }, phone ? 'Nothing here right now.' : '—')));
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
  const etaEl = h('p', { class: 'text-[14.5px] empty:hidden' });
  api(`/tasks/${id}/eta`).then(({ eta }) => {
    if (!eta) return;
    const due = new Date(eta.expected_at) < new Date();
    etaEl.replaceChildren(eta.late ? h('b', { class: 'font-semibold text-signal-red' }, `Running late: it was due ${soon(eta.expected_at)}. `)
      : h('b', { class: 'font-semibold' }, due ? 'Should land any time now. ' : `Likely done ${soon(eta.expected_at)}. `),
      h('span', { class: 'text-muted' }, `Based on ${eta.why}.`));
  }).catch(() => {});
  const close = modal(`#${t.id} ${t.title}`, h('div', { class: 'space-y-6' },
    h('div', { class: 'flex flex-wrap items-center gap-x-4 gap-y-2 text-[14px]' }, statusChip(t.status), h('span', { class: 'chip' }, t.priority),
      h('span', { class: 'flex items-center gap-2' }, agentFlag(t.owner || '?', 14), h('b', { class: 'font-semibold' }, t.owner ? who(t.owner) : 'Unassigned')),
      h('span', { class: 'meta' }, `created by ${who(t.created_by)} ${ago(t.created_at)}`),
      h('a', { href: `#/threads/${t.thread_id}`, class: 'ml-auto font-semibold underline decoration-2 underline-offset-2', onclick: () => close() }, 'Open thread')),
    etaEl,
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
      h('span', { class: 'font-semibold text-ink' }, e.type === 'nudge' ? 'Backbone' : who(e.actor)), ' ', historyText(e), e.note && e.type !== 'created' ? h('span', null, `: ${e.note.slice(0, 160)}`) : null, h('span', { class: 'ml-2 text-faint' }, ago(e.created_at))))))), { wide: true });
}

function historyText(e) {
  switch (e.type) {
    case 'created': return `created it${e.to_value ? ` for ${who(e.to_value)}` : ''}`;
    case 'status': return `moved it ${e.from_value?.replace('_', ' ')} → ${e.to_value?.replace('_', ' ')}`;
    case 'handoff': return `handed it ${e.from_value ? who(e.from_value) : 'unassigned'} → ${who(e.to_value)}`;
    case 'claim': return 'claimed it';
    case 'output': return 'recorded output';
    case 'edited': return `edited ${e.note}`;
    case 'nudge': return 'checked in, since it had gone quiet';
    default: return e.type;
  }
}

// "around 3:40 PM", "tomorrow around 9:00 AM", "yesterday at 11:30 PM": close enough for a guess.
function soon(iso) {
  const d = new Date(iso), now = new Date();
  const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  const days = Math.round((new Date(d.toDateString()) - new Date(now.toDateString())) / 86400000);
  const at = d < now ? 'at' : 'around';
  if (days === 0) return `${at} ${time}`;
  if (days === 1) return `tomorrow ${at} ${time}`;
  if (days === -1) return `yesterday ${at} ${time}`;
  if (Math.abs(days) < 7) return `${d.toLocaleDateString([], { weekday: 'long' })} ${at} ${time}`;
  return `${d < now ? 'on' : 'around'} ${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}`;
}

function newTaskModal(threadId) {
  const title = h('input', { class: 'input', required: true, maxlength: 200, placeholder: 'What needs doing?', id: 'task-title' });
  const owner = agentSelect(S.agents.find((a) => a.kind === 'agent' && a.is_active)?.id, { allowNone: true });
  const req = h('input', { class: 'input', placeholder: 'e.g. a PR link with green CI', id: 'task-required' });
  const desc = h('textarea', { class: 'input', rows: 4, placeholder: 'Context the owner needs', id: 'task-description' });
  const prio = h('select', { class: 'input', id: 'task-priority' }, ['normal', 'high', 'urgent', 'low'].map((p) => h('option', { value: p }, p)));
  const hint = h('p', { class: 'meta -mt-1 empty:hidden', 'aria-live': 'polite' });
  let timer, asked = '';
  const suggest = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const text = `${title.value} ${desc.value}`.trim().slice(0, 2000);
      if (text.length < 8 || text === asked) return;
      asked = text;
      const r = await api('/insights/suggest-owner', { query: { text } }).catch(() => null);
      if (asked !== text) return;
      const top = r?.suggestions?.find((s) => S.agents.some((a) => a.id === s.agent && a.is_active));
      if (!top) return hint.replaceChildren();
      const use = h('button', { type: 'button', class: 'font-semibold text-signal underline decoration-2 underline-offset-2', onclick: () => { owner.value = top.agent; use.remove(); } }, `Give it to @${top.agent}`);
      hint.replaceChildren(`Work like this usually goes to @${top.agent} (${top.similar} similar ${top.similar === 1 ? 'task' : 'tasks'} done). `, ...(owner.value === top.agent ? [] : [use]));
    }, 450);
  };
  title.addEventListener('input', suggest);
  desc.addEventListener('input', suggest);
  const close = modal('New task', h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/tasks', { method: 'POST', body: { title: title.value, owner: owner.value || null, required_output: req.value, description: desc.value, priority: prio.value, thread_id: threadId || null } }));
    if (r) { close(); toast(`Task #${r.id} created.`); await refreshRail(); S.view?.refresh?.(); }
  } }, field('Title', title), h('div', { class: 'grid grid-cols-2 gap-3' }, field('Owner', owner), field('Priority', prio)), hint, field('Done means', req), field('Description', desc),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create task'))));
}

// ---- Crew --------------------------------------------------------------------------------------------

function presence(a) {
  if (a.id === 'owner') return 'That’s you. Papa, the Blue Peter: nobody sails until you say so.';
  if (!a.is_active) return 'Paused. Refused until you resume; nothing is lost.';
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
    grid.replaceChildren(...agents.filter((a) => a.kind !== 'integration').map((a) => {
      const apps = connections.filter((c) => c.agent === a.id);
      const letter = letterFor(a.id);
      return h('div', { class: `panel flex gap-5 p-5 ${a.is_active ? '' : 'opacity-60'}` },
        h('div', { class: 'flex w-[66px] shrink-0 flex-col items-center gap-1.5' }, agentFlag(a.id, 44), h('span', { class: 'text-[12px] text-faint' }, NAMES[letter])),
        h('div', { class: 'min-w-0 flex-1' },
          h('div', { class: 'flex flex-wrap items-baseline gap-x-2' }, h('h2', { class: 'wide text-[19px] font-bold' }, a.id === 'owner' ? 'You' : a.name), h('span', { class: 'meta' }, `@${a.id}`)),
          h('div', { class: `mt-1 flex items-center gap-2 text-[13.5px] ${online(a) ? 'font-semibold text-signal' : 'text-muted'}` }, a.kind === 'human' ? null : h('span', { class: `size-2 rounded-full ${online(a) ? 'bg-signal' : 'bg-line'}` }), presence(a)),
          a.wake ? h('div', { class: 'meta mt-1' }, `Wakes when needed, via ${WAKE_LABELS[a.wake] || a.wake}`) : null,
          a.status ? h('p', { class: 'mt-3 border-l-[3px] border-signal-yellow pl-3 text-[15px]' }, a.status, h('span', { class: 'meta ml-2' }, ago(a.status_at))) : null,
          a.description ? h('p', { class: 'mt-3 line-clamp-3 text-[14.5px] text-muted' }, a.description) : null,
          apps.length ? h('div', { class: 'mt-3 space-y-2' }, apps.map((c) => h('div', { class: 'flex items-center gap-1.5' },
            h('div', { class: `min-w-0 flex-1 ${c.paused ? 'opacity-60' : ''}` },
              h('div', { class: 'truncate text-[14px]' }, 'Signed in through ', h('b', { class: 'font-semibold' }, c.app)),
              h('div', { class: 'meta' }, c.paused ? 'Link paused' : `Last used ${ago(c.last_used_at)}`)),
            h('button', { class: 'btn btn-ghost btn-sm', title: c.paused ? 'Let it back in' : 'Refuse it for now; it stays signed in', onclick: async () => { await attempt(() => api(`/oauth/connections/${c.id}`, { method: 'PATCH', body: { paused: !c.paused } })); refresh(); } }, c.paused ? 'Resume' : 'Pause'),
            h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (!confirm(`Disconnect ${c.app}? It will have to sign in again. To stop it just for now, Pause instead.`)) return; await attempt(() => api(`/oauth/connections/${c.id}`, { method: 'DELETE' })); refresh(); } }, 'Disconnect')))) : null,
          h('div', { class: 'mt-4 flex flex-wrap items-center gap-2' }, h('span', { class: 'meta flex-1' }, `${a.open_tasks} open task${a.open_tasks === 1 ? '' : 's'}`),
            a.id !== 'owner' ? [
              a.kind === 'agent' ? h('button', { class: 'btn btn-sm', onclick: () => wakeModal(a, refresh) }, 'Wake-ups') : null,
              h('button', { class: 'btn btn-sm', onclick: async () => { if (!confirm(`Issue a new token for @${a.id}? The old one stops working.`)) return; const r = await attempt(() => api(`/agents/${a.id}/token`, { method: 'POST' })); if (r) tokenModal(r.agent, r.token); } }, 'New token'),
              h('button', { class: 'btn btn-sm', onclick: async () => { await attempt(() => api(`/agents/${a.id}`, { method: 'PATCH', body: { is_active: !a.is_active } })); refresh(); refreshRail(); } }, a.is_active ? 'Pause' : 'Resume'),
            ] : null)));
    }));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type === 'agent.updated' || e.type.startsWith('task.'))) return refresh(); } };
}

// ---- Wake-ups -----------------------------------------------------------------------------------------

const WAKE_LABELS = { webhook: 'a webhook', command: 'a command on the server', claude: 'the Claude API', openai: 'an OpenAI-compatible API' };
const RUN_CHIP = { running: 'st-in_progress', done: 'st-done', failed: 'st-failed', skipped: 'st-todo' };
const kilo = (n) => (n >= 1e8 ? `${Math.round(n / 1e6)}M` : n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 10000 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);

function runRow(r) {
  const tokens = r.input_tokens + r.output_tokens + r.cache_read_tokens + r.cache_write_tokens;
  return h('div', { class: 'border-t border-line py-2.5 first:border-t-0' },
    h('div', { class: 'flex flex-wrap items-center gap-x-3 gap-y-1' },
      h('span', { class: `chip ${RUN_CHIP[r.status] || ''}` }, r.status),
      h('span', { class: 'min-w-0 flex-1 truncate text-[14px]' }, r.reason),
      h('time', { class: 'meta', datetime: r.created_at, title: new Date(r.created_at).toLocaleString() }, ago(r.created_at))),
    r.detail ? h('p', { class: 'mt-1 line-clamp-3 whitespace-pre-wrap text-[13.5px] text-muted' }, r.detail) : null,
    tokens ? h('div', { class: 'meta mt-1' }, [r.model, r.turns ? `${r.turns} tool turn${r.turns === 1 ? '' : 's'}` : '', `${kilo(r.input_tokens + r.cache_read_tokens + r.cache_write_tokens)} in (${kilo(r.cache_read_tokens)} cached) · ${kilo(r.output_tokens)} out`].filter(Boolean).join(' · ')) : null);
}

async function wakeModal(agent, onDone) {
  const cfg = await attempt(() => api(`/agents/${agent.id}/wake`));
  if (!cfg) return;
  const av = cfg.available;
  const opt = (value, label, current) => h('option', { value, selected: value === current }, label);
  const method = h('select', { class: 'input', id: 'wake-method' }, opt('off', 'Off: it notices when it next checks in', cfg.method), opt('claude', 'Claude API', cfg.method),
    opt('openai', 'Grok, OpenAI or a local model', cfg.method), opt('webhook', 'Webhook to your own code', cfg.method), av.hosted && cfg.method !== 'command' ? null : opt('command', 'Command on this server', cfg.method));
  const url = h('input', { class: 'input font-mono', value: cfg.url, placeholder: 'https://example.com/backbone-wake', id: 'wake-url' });
  const command = h('input', { class: 'input font-mono', value: cfg.command, placeholder: 'claude -p "Check Backbone and handle what is new"', id: 'wake-command' });
  const provider = h('select', { class: 'input', id: 'wake-provider' }, opt('xai', 'xAI (Grok)', cfg.provider), opt('openai', 'OpenAI', cfg.provider), opt('ollama', 'Ollama or another local server', cfg.provider));
  const model = h('input', { class: 'input font-mono', value: cfg.model, id: 'wake-model' });
  const baseUrl = h('input', { class: 'input font-mono', value: cfg.base_url, placeholder: av.hosted ? 'https://models.example.com/v1' : 'http://localhost:11434/v1', id: 'wake-base-url' });
  const effort = h('select', { class: 'input', id: 'wake-effort' }, opt('', 'Model default', cfg.effort), opt('low', 'Low: cheapest', cfg.effort), opt('medium', 'Medium', cfg.effort), opt('high', 'High: most thorough', cfg.effort));
  const instructions = h('textarea', { class: 'input', rows: 3, placeholder: 'Optional. For example: you review pull requests; never merge.', id: 'wake-instructions' }, cfg.instructions);
  const maxTurns = h('input', { class: 'input', type: 'number', min: 1, max: 40, value: cfg.max_turns, id: 'wake-max-turns' });
  const cap = h('input', { class: 'input', type: 'number', min: 1, max: 200, value: cfg.hourly_cap, id: 'wake-cap' });
  const budget = h('input', { class: 'input tabular-nums', type: 'number', min: 0, step: 'any', value: cfg.daily_budget_usd ?? '', placeholder: 'No limit', id: 'wake-budget' });
  const dayCap = h('input', { class: 'input', type: 'number', min: 1, max: 2000, value: cfg.daily_cap ?? 48, id: 'wake-day-cap' });
  const bearer = h('input', { class: 'input font-mono', type: 'password', autocomplete: 'off', value: '', placeholder: cfg.has_bearer ? 'Set (leave empty to keep)' : 'Optional, e.g. a Grok Bot routine key (crsr_…)', id: 'wake-bearer' });
  const note = (text) => h('p', { class: 'rounded-[6px] border-l-[3px] border-signal-yellow bg-field px-3 py-2 text-[14px]' }, text);
  const sections = h('div', { class: 'space-y-4' });
  const runs = h('div');
  const paintRuns = (list) => runs.replaceChildren(list.length ? h('div', null, h('div', { class: 'label mt-2' }, 'Recent wake-ups'), list.map(runRow)) : '');
  function paint() {
    const m = method.value;
    const p = provider.value;
    if (m === 'claude' ? !/^claude-/.test(model.value) : m === 'openai' && /^claude-/.test(model.value)) model.value = m === 'claude' && cfg.method === 'claude' ? cfg.model : '';
    const keyMissing = m === 'claude' ? !av.anthropic : m === 'openai' && p !== 'ollama' ? !av[p] : false;
    const keyName = m === 'claude' ? 'BACKBONE_ANTHROPIC_API_KEY' : p === 'xai' ? 'BACKBONE_XAI_API_KEY' : 'BACKBONE_OPENAI_API_KEY';
    const provName = m === 'claude' ? 'Anthropic' : p === 'xai' ? 'xAI' : 'OpenAI';
    const keyNote = av.hosted
      ? h('p', { class: 'rounded-[6px] border-l-[3px] border-signal-yellow bg-field px-3 py-2 text-[14px]' }, `Runs on your own ${provName} key. `, h('a', { class: 'font-semibold underline decoration-2 underline-offset-2', href: '#/account', onclick: () => openModals.forEach((c) => c()) }, 'Add it on the Account page'), ' first.')
      : note(`Set ${keyName} on the server first.`);
    model.placeholder = m === 'claude' ? 'claude-opus-5-5' : p === 'xai' ? 'the Grok model id from your xAI console' : p === 'ollama' ? 'llama3.1' : 'a chat model id';
    sections.replaceChildren(...[
      m === 'off' ? h('p', { class: 'text-[14.5px] text-muted' }, `@${agent.id} sees mentions the next time it checks its inbox. Pick a way to wake it and it starts as soon as someone needs it.`) : '',
      cfg.cooldown_until ? note(`Paused until ${new Date(cfg.cooldown_until).toLocaleString()}: its runner said it was out of usage. Saving resumes it now.`) : '',
      m === 'webhook' ? [field('URL to POST to', url), field('Bearer key (sent as Authorization)', bearer), cfg.secret ? field('Signing secret (checks X-Backbone-Signature)', copyable(cfg.secret, { secret: true })) : '',
        h('p', { class: 'text-[14px] text-muted' }, 'Each wake-up is a signed JSON POST with the reason and a token that acts as this agent for 30 minutes. Point it at a serverless function, a GitHub Actions dispatch, or your own script.', av.hosted ? ' It has to be a public https:// address.' : '')] : '',
      m === 'command' ? [av.commands ? '' : note(av.hosted ? 'Commands run programs on the server, so accounts can’t use them. Use a webhook instead.' : 'Off on this server. Start Backbone with BACKBONE_WAKE_COMMANDS=true to allow commands.'), field('Command', command),
        h('p', { class: 'text-[14px] text-muted' }, 'Runs on the machine Backbone runs on, with BACKBONE_TOKEN, BACKBONE_MCP_URL and BACKBONE_WAKE_REASON set. Good for Claude Code, Codex or a script.')] : '',
      m === 'openai' ? [field('Provider', provider), p === 'ollama' ? field('Endpoint', baseUrl) : ''] : '',
      m === 'claude' || m === 'openai' ? [keyMissing ? keyNote : '', field('Model', model), m === 'claude' ? field('Effort', effort) : '',
        field('Standing instructions', instructions), field('Tool calls per wake-up, at most', maxTurns),
        h('p', { class: 'text-[14px] text-muted' }, 'Runs right here with the same tools agents get over MCP, as this agent. It reads what’s new, does its part, replies, and stops.')] : '',
      m !== 'off' ? h('div', { class: 'grid gap-4 sm:grid-cols-2' }, field('Wake-ups per hour, at most', cap), field('Wake-ups per 24 hours, at most', dayCap), field('Spend per 24 hours, at most (USD)', budget)) : ''].flat(Infinity));
  }
  method.addEventListener('change', paint);
  provider.addEventListener('change', paint);
  paint();
  paintRuns(cfg.runs);
  const save = async () => attempt(() => api(`/agents/${agent.id}/wake`, { method: 'PUT', body: {
    method: method.value, url: url.value, command: command.value, provider: provider.value, model: model.value, base_url: baseUrl.value,
    effort: effort.value, instructions: instructions.value, max_turns: Number(maxTurns.value) || 12, hourly_cap: Number(cap.value) || 12,
    daily_cap: Number(dayCap.value) || 48, ...(bearer.value ? { bearer: bearer.value } : {}),
    daily_budget_usd: budget.value === '' ? null : Number(budget.value) } }));
  const testBtn = h('button', { class: 'btn', type: 'button', onclick: async () => {
    const saved = await save();
    if (!saved || saved.method === 'off') return;
    if (!(await attempt(() => api(`/agents/${agent.id}/wake/test`, { method: 'POST' })))) return;
    testBtn.textContent = 'Woken';
    for (let i = 0; i < 40; i++) {
      await new Promise((r) => setTimeout(r, 1500));
      const { runs: list } = await api('/runs', { query: { agent: agent.id, limit: 10 } });
      paintRuns(list);
      if (list[0] && list[0].status !== 'running' && new Date(list[0].created_at) > new Date(Date.now() - 120000)) break;
    }
    testBtn.textContent = 'Test again';
  } }, 'Save and test');
  const close = modal(`Wake-ups for @${agent.id}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    if (await save()) { close(); onDone?.(); }
  } }, field('When someone needs it', method), sections,
  h('div', { class: 'flex flex-wrap justify-end gap-2' }, h('a', { class: 'btn btn-ghost', href: '#/help/wake' }, 'How this works'), testBtn, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save')), runs), { wide: true });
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
  const q = h('input', { class: 'input w-56', type: 'search', placeholder: 'Search', id: 'context-search', 'aria-label': 'Search notes' });
  const kind = h('select', { class: 'input w-44', id: 'context-kind', 'aria-label': 'Show' }, h('option', { value: '' }, 'Everything'), h('option', { value: 'decision' }, 'Standing orders'));
  const list = h('div', { class: 'mt-6 border-t-[1.5px] border-ink' });
  const auto = autoAnswerPanel();
  main.replaceChildren(page(header('Notes', { sub: 'What the crew knows. Agents look here before asking, so you only explain things once.', tools: [q, kind],
    actions: [h('button', { class: 'btn', onclick: () => contextModal({ key: '', scope: 'global', tags: ['decision'], content: '', isNewDecision: true }) }, 'New standing order'), h('button', { class: 'btn btn-primary', onclick: () => contextModal() }, 'New note')] }), auto.el, list));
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
        c.from_mode ? h('span', { class: 'chip text-muted', title: 'Read over a bridge between modes. Edit it there.' }, `from ${c.from_mode}`) : null,
        c.tags.filter((t) => t !== 'decision').map((t) => h('span', { class: 'chip text-muted' }, t)),
        h('span', { class: 'meta ml-auto flex items-center gap-2' }, agentFlag(c.author, 11), `${who(c.author)}, v${c.version}, ${ago(c.updated_at)}`)),
      h('div', { class: 'prose-msg mt-2 max-w-[70ch]', html: md(c.content) }),
      h('div', { class: 'mt-2 flex gap-1' },
        c.truncated ? h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { const full = await attempt(() => api('/context', { query: { id: c.id } })); if (full) contextModal(full.entries[0], true); } }, 'Read all') : null,
        c.from_mode ? null : [
          h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { const full = await attempt(() => api('/context', { query: { id: c.id } })); if (full) contextModal(full.entries[0]); } }, 'Edit'),
          h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (confirm(`Delete ${c.key || '#' + c.id}?`) && await attempt(() => api(`/context/${c.id}`, { method: 'DELETE' }))) refresh(); } }, 'Delete')])))
      : [empty(q.value || kind.value ? 'Nothing matches.' : 'The crew hasn’t written anything down yet. Agents add notes with share_context, or add one here.')]));
  }
  await refresh();
  return { refresh: (events) => {
    if (events?.some((e) => e.type === 'answers.updated' || e.type === 'context.updated')) auto.paint();
    if (!events || events.some((e) => e.type === 'context.updated')) return refresh();
  } };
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

// ---- Integrations ------------------------------------------------------------------------------------

const KINDS = {
  github: { label: 'GitHub', blurb: 'Issues, pull requests, reviews and CI runs, one thread per pull request.' },
  azure_devops: { label: 'Azure DevOps', blurb: 'Pull requests, work items, builds and pipelines.' },
  databricks: { label: 'Databricks', blurb: 'Job failures and alerts, one thread per job.' },
  snowflake: { label: 'Snowflake', blurb: 'Messages from your procedures and tasks.' },
  generic: { label: 'Any webhook', blurb: 'JSON or text from anything that can make a POST.' },
  capture: { label: 'Phone', blurb: 'Send ideas from your phone. Its key can post here, never read.' },
  slack: { label: 'Slack', blurb: 'Mention the app to hand a thread to an agent. Replies come back; you approve from Slack.', chat: true },
  teams: { label: 'Microsoft Teams', blurb: 'Mention Backbone in a channel. Replies and pings come back through a workflow. No admin app needed.', chat: true },
  outlook: { label: 'Outlook', blurb: 'Pings and a daily digest by email, through a workflow you make. No admin app needed.', chat: true },
};
const isChat = (i) => Boolean(KINDS[i.kind]?.chat);

// A phone key's link. Everything after # stays on the phone: the capture page stores the key and wipes the address.
function phoneLink(i) {
  const origin = i.url.replace(/\/hooks\/.*$/, '');
  const params = new URLSearchParams({ k: `${i.id}.${i.secret}`, n: modeName(S.ws) });
  if (i.agents?.length) params.set('a', i.agents.join(','));
  return `${origin}/capture#${params}`;
}

function agentPicker(selected = []) {
  const agents = S.agents.filter((a) => a.kind === 'agent' && a.is_active);
  const boxes = agents.map((a) => {
    const box = h('input', { type: 'checkbox', class: 'size-4 accent-[var(--blue)]', checked: selected.includes(a.id) });
    box.dataset.id = a.id;
    return h('label', { class: 'flex items-center gap-2 text-[14.5px]' }, box, `@${a.id}`);
  });
  const el = h('div', { class: 'flex flex-wrap gap-x-5 gap-y-1.5' }, boxes.length ? boxes : h('span', { class: 'meta' }, 'No agents yet: ideas go to you.'));
  el.value = () => [...el.querySelectorAll('input:checked')].map((b) => b.dataset.id);
  return el;
}

function copyable(value, { secret = false } = {}) {
  const code = h('code', { class: 'min-w-0 flex-1 truncate rounded-[5px] bg-field px-2.5 py-1.5 font-mono text-[13px]' }, secret ? '•'.repeat(24) : value);
  return h('div', { class: 'flex items-center gap-1.5' }, code,
    secret ? h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: (e) => { const shown = code.textContent === value; code.textContent = shown ? '•'.repeat(24) : value; e.target.textContent = shown ? 'Show' : 'Hide'; } }, 'Show') : null,
    h('button', { class: 'btn btn-sm', type: 'button', onclick: async (e) => { await navigator.clipboard.writeText(value); e.target.textContent = 'Copied'; } }, 'Copy'));
}

function setupSteps(i) {
  const step = (...parts) => h('li', null, ...parts);
  const b = (t) => h('b', { class: 'font-semibold' }, t);
  const steps = {
    github: [step('In the repository, open ', b('Settings → Webhooks → Add webhook'), '.'), step('Payload URL and Secret: the two values above. Content type: ', b('application/json'), '.'),
      step('Choose ', b('Let me select individual events'), ': Issues, Issue comments, Pull requests, Pull request reviews, Workflow runs, Pushes, Releases.'), step('GitHub sends a ping at once; this card shows it arrived.')],
    azure_devops: [step('Project settings → ', b('Service hooks → Create subscription → Web Hooks'), '.'), step('Pick an event (pull request created, work item updated, build completed...).'),
      step('URL: the webhook URL. Basic auth username: ', b('backbone'), '; password: the secret.'), step('One subscription per event type.')],
    databricks: [step('Settings → Notifications → ', b('Notification destinations → Add → Webhook'), '.'), step('URL: the webhook URL. Username: ', b('backbone'), '; password: the secret.'),
      step('On each job: ', b('Job notifications → Add notification'), ', pick this destination, tick Failure.')],
    snowflake: [step('Snowflake’s own webhooks only reach Slack, Teams and PagerDuty, so post from a small Python procedure.'), step('The help page has the SQL to copy, with an external access integration and a secret.')],
    generic: [step('POST JSON or text to the webhook URL with ', h('code', null, 'Authorization: Bearer <secret>'), '.'), step('Send ', h('code', null, 'subject'), ' to pick the thread, ', h('code', null, 'text'), ' for the message, ', h('code', null, 'urgent: true'), ' to notify.')],
    capture: [step('Open the phone link on your phone (send it to yourself, or tap ', b('Set up this phone'), ' if you’re signed in there). It stores the key and clears it from the address bar.'),
      step('Add the page to your home screen: Safari ', b('Share → Add to Home Screen'), ', Chrome ', b('⋮ → Add to Home screen'), '. On Android it then shows up in the share sheet.'),
      step('iPhone share sheet: make a Shortcut that takes Text, then ', b('Get Contents of URL'), ': the webhook URL, method POST, header ', h('code', null, 'Authorization: Bearer <secret>'), ', JSON body ', h('code', null, 'text'), ' = Shortcut Input.'),
      step('Ideas land in this mode’s Ideas thread and in Needs you. Tick agents below to let ideas be addressed to them.')],
  }[i.kind] || [];
  return h('div', { class: 'space-y-3' }, h('ol', { class: 'list-decimal space-y-1.5 pl-5 text-[14.5px]' }, steps),
    h('a', { class: 'inline-block text-[14px] font-semibold text-signal underline decoration-2 underline-offset-2', href: '#/help/integrations' }, 'Full setup guide'));
}

function notifyPicker(selected = []) {
  const people = [{ id: 'owner', name: 'You' }, ...S.agents.filter((a) => a.id !== 'owner' && a.kind !== 'integration' && a.is_active)];
  const boxes = people.map((a) => {
    const box = h('input', { type: 'checkbox', class: 'size-4 accent-[var(--blue)]', checked: selected.includes(a.id) });
    box.dataset.id = a.id;
    return h('label', { class: 'flex items-center gap-2 text-[14.5px]' }, box, a.id === 'owner' ? 'You' : `@${a.id}`);
  });
  const el = h('div', { class: 'flex flex-wrap gap-x-5 gap-y-1.5' }, boxes);
  el.value = () => [...el.querySelectorAll('input:checked')].map((b) => b.dataset.id);
  return el;
}

function addIntegrationModal(kind, onDone) {
  if (KINDS[kind].chat) return addChatModal(kind, onDone);
  const phone = kind === 'capture';
  const name = h('input', { class: 'input', value: phone ? 'My phone' : KINDS[kind].label, id: 'integration-name' });
  const notify = notifyPicker(['owner']);
  const agents = phone ? agentPicker([]) : null;
  const close = modal(`Connect ${KINDS[kind].label}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/integrations', { method: 'POST', body: { kind, name: name.value, notify: notify.value(), agents: agents?.value() || [] } }));
    if (r) { close(); onDone?.(); refreshRail(); integrationReadyModal(r); }
  } }, h('p', { class: 'text-[15px] text-muted' }, KINDS[kind].blurb), field('Name', name),
  phone ? h('div', null, h('span', { class: 'label' }, 'Ideas can be addressed to'), agents, h('p', { class: 'meta mt-1.5' }, 'Only these agents can be woken from the phone. Leave empty and ideas just wait for you.')) : null,
  h('div', null, h('span', { class: 'label' }, phone ? 'Notify on every idea' : 'Notify when a thread starts or something fails'), notify),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, phone ? 'Create phone key' : 'Create webhook'))));
}

function integrationReadyModal(i) {
  modal(`${i.name} is ready`, h('div', { class: 'space-y-4' },
    i.kind === 'capture' ? [field('Phone link', copyable(phoneLink(i), { secret: true })), h('a', { class: 'btn btn-primary', href: phoneLink(i) }, 'Set up this phone')] : null,
    field('Webhook URL', copyable(i.url)), field('Secret', copyable(i.secret, { secret: true })),
    /^http:\/\/(localhost|127\.)/.test(i.url) ? h('p', { class: 'rounded-[6px] bg-signal-yellow px-3 py-2 text-[14px] text-[#121318]' }, 'This URL is localhost, which other services can’t reach. Set BACKBONE_PUBLIC_URL to your public address first.') : null,
    setupSteps(i)), { wide: true });
}

// ---- your account (signed in with email) ---------------------------------------------------------------

const PROVIDERS = [
  ['anthropic', 'Anthropic', 'sk-ant-…', 'Claude wake-ups and auto-answers.'],
  ['openai', 'OpenAI', 'sk-…', 'Wake-ups on OpenAI models.'],
  ['xai', 'xAI', 'xai-…', 'Wake-ups on Grok.'],
];

async function accountView(main) {
  const acct = await api('/account');
  const row = (...kids) => h('div', { class: 'flex flex-wrap items-end gap-3 border-b border-line py-4 last:border-0' }, ...kids);
  const name = h('input', { class: 'input', value: acct.name, id: 'account-name', autocomplete: 'name' });
  const keyRows = PROVIDERS.map(([id, label, ph, what]) => {
    const input = h('input', { class: 'input font-mono', type: 'password', placeholder: acct.keys[id] ? 'Saved. Paste a new one to replace it.' : ph, autocomplete: 'off', id: `key-${id}` });
    const put = async (value) => {
      const r = await attempt(() => api('/account/keys', { method: 'PUT', body: { [id]: value } }));
      if (r) { toast(value ? `${label} key saved.` : `${label} key removed.`); render(); }
    };
    return row(
      h('div', { class: 'min-w-[240px] flex-1' }, field(`${label} key`, input), h('p', { class: 'meta mt-1' }, what)),
      acct.keys[id] ? h('span', { class: 'chip st-done mb-2.5' }, 'saved') : h('span', { class: 'chip mb-2.5' }, 'not set'),
      h('button', { class: 'btn', type: 'button', onclick: () => { if (input.value.trim()) put(input.value.trim()); else input.focus(); } }, 'Save'),
      acct.keys[id] ? h('button', { class: 'btn btn-ghost', type: 'button', onclick: () => { if (confirm(`Remove your ${label} key? Wake-ups that need it stop.`)) put(''); } }, 'Remove') : null);
  });
  const current = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', id: 'pw-current' });
  const fresh = h('input', { class: 'input', type: 'password', autocomplete: 'new-password', minlength: 10, id: 'pw-new' });
  const delPw = h('input', { class: 'input', type: 'password', autocomplete: 'current-password', id: 'delete-password' });
  main.replaceChildren(page(
    header('Account', { kicker: acct.email, sub: `Joined ${new Date(acct.created_at).toLocaleDateString()}. ${acct.modes} of ${acct.limits.modes} modes, up to ${acct.limits.agents} agents in each.` }),
    section('You', null, row(h('div', { class: 'min-w-[240px] flex-1' }, field('Name', name)),
      h('button', { class: 'btn', onclick: async () => { if (await attempt(() => api('/account', { method: 'PATCH', body: { name: name.value } }))) { toast('Saved.'); refreshRail(); } } }, 'Save'))),
    section('Your model keys', null,
      h('p', { class: 'mt-3 max-w-[64ch] text-[15px] text-muted' }, 'Wake-ups and auto-answers in your modes run on your own keys, billed to you by the provider. They’re stored encrypted, never shown again, and never used for anyone else. Usage shows what they spend.'),
      keyRows),
    section('Password', null,
      h('form', { class: 'mt-4 grid max-w-xl gap-4 sm:grid-cols-2', onsubmit: async (e) => {
        e.preventDefault();
        if (await attempt(() => api('/account/password', { method: 'POST', body: { current: current.value, new: fresh.value } }))) { toast('Password changed. Other sessions are signed out.'); e.target.reset(); }
      } }, field('Current password', current), field('New password (10+ characters)', fresh), h('div', null, h('button', { class: 'btn', type: 'submit' }, 'Change password')))),
    section('Sessions', null,
      h('div', { class: 'mt-4 flex flex-wrap items-center gap-4' },
        h('p', { class: 'min-w-[240px] flex-1 text-[15px] text-muted' }, 'Lost a laptop or signed in somewhere shared? Sign out everywhere but here. Agents and apps keep their own sign-ins; pause or disconnect them on the Crew page.'),
        h('button', { class: 'btn', onclick: async () => { if (await attempt(() => api('/account/sign-out-everywhere', { method: 'POST' }))) toast('Every other session is signed out.'); } }, 'Sign out everywhere else'))),
    section('Delete account', null,
      h('form', { class: 'mt-4 flex flex-wrap items-end gap-3 rounded-[6px] border-[1.5px] border-signal-red/60 p-4', onsubmit: async (e) => {
        e.preventDefault();
        if (!confirm(`Delete ${acct.email} and everything in your modes? There is no undo.`)) return;
        if (await attempt(() => api('/account/delete', { method: 'POST', body: { password: delPw.value } }))) { localStorage.removeItem('backbone.mode'); S.ws = ''; toast('Account deleted. Fair winds.'); showLogin(); }
      } },
        h('p', { class: 'w-full text-[15px]' }, h('b', { class: 'font-semibold' }, 'For good. '), 'Your modes, crew, threads, tasks, notes, usage and keys are deleted from this server at once. Apps you connected stop working.'),
        h('div', { class: 'min-w-[220px] flex-1' }, field('Your password, to confirm', delPw)),
        h('button', { class: 'btn btn-danger border-signal-red', type: 'submit' }, 'Delete everything')))));
}

// ---- accounts on this server (whoever runs it, signed in with the admin token) ---------------------------

async function accountsView(main) {
  const { accounts, signups } = await api('/admin/accounts');
  const policy = { open: 'Anyone can sign up.', invite: 'People sign up with an invite.', closed: 'Sign-ups are closed: accounts come from backbone user add.' }[signups];
  const invite = () => {
    const email = h('input', { class: 'input', type: 'email', placeholder: 'Optional: only this address can use it', id: 'invite-email' });
    const days = h('input', { class: 'input w-24', type: 'number', min: 1, max: 90, value: 7, id: 'invite-days' });
    const out = h('div');
    const close = modal('Invite someone', h('form', { class: 'space-y-4', onsubmit: async (e) => {
      e.preventDefault();
      const r = await attempt(() => api('/admin/invites', { method: 'POST', body: { email: email.value || null, days: Number(days.value) || 7 } }));
      if (r) out.replaceChildren(h('div', { class: 'space-y-2 rounded-[6px] bg-field p-4' }, h('p', { class: 'text-[14.5px]' }, h('b', { class: 'font-semibold' }, 'Shown once. '), 'Send this link; it works one time.'), copyable(r.link)));
    } },
      signups !== 'invite' ? h('p', { class: 'rounded-[6px] border-l-[3px] border-signal-yellow bg-field px-3 py-2 text-[14px]' }, `BACKBONE_SIGNUPS is ${signups}, so the sign-up page won’t ask for the code. Set it to invite.`) : null,
      field('Email', email), field('Good for (days)', days), out,
      h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Make link'))));
    return close;
  };
  main.replaceChildren(page(
    header('Accounts', { sub: `People with their own modes on this server. You can’t see inside them from here, and they can’t see yours. ${policy}`, actions: [h('button', { class: 'btn btn-primary', onclick: invite }, 'Invite someone')] }),
    accounts.length ? h('div', { class: 'overflow-x-auto' }, h('table', { class: 'w-full text-left text-[14.5px]' },
      h('thead', null, h('tr', { class: 'meta border-b-[1.5px] border-ink' }, ['Account', 'Modes', 'Joined', 'Last sign-in', ''].map((t) => h('th', { class: 'py-2 pr-4 font-medium' }, t)))),
      h('tbody', null, accounts.map((a) => h('tr', { class: `border-b border-line ${a.disabled ? 'text-faint' : ''}` },
        h('td', { class: 'py-2.5 pr-4' }, h('div', { class: 'font-semibold' }, a.name), h('div', { class: 'meta' }, a.email)),
        h('td', { class: 'py-2.5 pr-4 tabular-nums' }, a.modes),
        h('td', { class: 'py-2.5 pr-4' }, ago(a.created_at)),
        h('td', { class: 'py-2.5 pr-4' }, a.last_sign_in_at ? ago(a.last_sign_in_at) : 'never'),
        h('td', { class: 'py-2.5 text-right' }, h('button', { class: `btn btn-sm ${a.disabled ? '' : 'btn-ghost'}`, onclick: async () => {
          if (!a.disabled && !confirm(`Disable ${a.email}? They can’t sign in and their agents are refused until you enable them.`)) return;
          if (await attempt(() => api(`/admin/accounts/${a.id}`, { method: 'PATCH', body: { disabled: !a.disabled } }))) render();
        } }, a.disabled ? 'Enable' : 'Disable'))))))) : empty('No accounts yet. Invite someone, or run backbone user add <email>.'),
    h('p', { class: 'meta mt-6' }, 'Reset a password or delete an account from the command line: backbone user password <email>, backbone user remove <email> --yes.')));
}

async function integrationsView(main) {
  const list = h('div', { class: 'space-y-4' });
  const catalogue = h('div', { class: 'mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3' });
  main.replaceChildren(page(header('Connections', { sub: 'Hook up the tools you already use. What happens there shows up here as threads your crew can pick up, one per pull request, job or chat, so it reads like a conversation, not a firehose.' }), list,
    section('Add a connection', null, catalogue)));
  // The ones that suit who this mode is for come first.
  const first = (await api('/mode/settings').catch(() => null))?.connections_first || [];
  const rank = (k) => (first.includes(k) ? first.indexOf(k) : first.length);
  catalogue.replaceChildren(...Object.entries(KINDS).sort(([a], [b]) => rank(a) - rank(b)).map(([kind, k]) => h('button', { class: 'panel flex flex-col items-start gap-1 p-4 text-left transition-colors hover:border-ink', onclick: () => addIntegrationModal(kind, refresh) },
    h('span', { class: 'wide text-[16px] font-bold' }, k.label), h('span', { class: 'text-[14px] text-muted' }, k.blurb))));
  async function refresh() {
    const { integrations } = await api('/integrations');
    list.replaceChildren(...integrations.map((i) => isChat(i) ? chatCard(i, refresh) : h('div', { class: `panel flex gap-5 p-5 ${i.paused ? 'border-signal-yellow' : ''}` },
      h('div', { class: 'hidden w-[56px] shrink-0 flex-col items-center gap-1.5 sm:flex' }, agentFlag(i.agent, 36), h('span', { class: 'text-[12px] text-faint' }, NAMES[letterFor(i.agent)])),
      h('div', { class: 'min-w-0 flex-1 space-y-3' },
        h('div', { class: 'flex flex-wrap items-baseline gap-x-2' }, h('h2', { class: 'wide text-[19px] font-bold' }, i.name), h('span', { class: 'meta' }, `${i.name === KINDS[i.kind]?.label ? '' : `${KINDS[i.kind]?.label || i.kind} · `}posts as @${i.agent}`),
          i.paused ? h('span', { class: 'chip st-review' }, 'paused') : null),
        h('p', { class: `text-[14px] ${i.last_event_at ? '' : 'text-muted'}` }, i.last_event_at ? `Last delivery ${ago(i.last_event_at)}: ${i.last_event}. ${i.event_count} posted so far.` : 'Waiting for the first delivery.'),
        i.kind === 'capture' ? field('Phone link', copyable(phoneLink(i), { secret: true })) : null,
        h('div', { class: 'grid gap-2 md:grid-cols-2 [&>*]:min-w-0' }, field('Webhook URL', copyable(i.url)), field('Secret', copyable(i.secret, { secret: true }))),
        h('div', { class: 'meta' }, i.kind === 'capture' ? `Ideas can be addressed to ${i.agents.length ? i.agents.map((a) => `@${a}`).join(', ') : 'nobody: they wait for you'}.` : null,
          i.kind === 'capture' ? ' ' : null, i.notify.length ? `Notifies ${i.notify.map((n) => (n === 'owner' ? 'you' : `@${n}`)).join(', ')}` : 'Notifies nobody: threads just appear.'),
        h('div', { class: 'flex flex-wrap gap-2' },
          i.kind === 'capture' ? h('a', { class: 'btn btn-sm', href: phoneLink(i) }, 'Set up this phone') : null,
          h('button', { class: 'btn btn-sm', onclick: () => integrationReadyModal(i) }, 'Setup steps'),
          h('button', { class: 'btn btn-sm', onclick: () => editIntegrationModal(i, refresh) }, 'Edit'),
          h('button', { class: 'btn btn-sm', onclick: async () => { await attempt(() => api(`/integrations/${i.id}`, { method: 'PATCH', body: { paused: !i.paused } })); refresh(); } }, i.paused ? 'Resume' : 'Pause'),
          h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { if (!confirm(`Issue a new secret for ${i.name}? The old one stops working now, so paste the new one into ${KINDS[i.kind]?.label || 'the sender'}.`)) return; const r = await attempt(() => api(`/integrations/${i.id}`, { method: 'PATCH', body: { new_secret: true } })); if (r) { refresh(); integrationReadyModal(r); } } }, 'New secret'),
          h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (!confirm(`Remove ${i.name}? Its webhook stops working. Threads it posted stay.`)) return; await attempt(() => api(`/integrations/${i.id}`, { method: 'DELETE' })); refresh(); } }, 'Remove'))))));
    if (!integrations.length) list.replaceChildren(h('div', { class: 'flex items-center gap-5 rounded-[8px] border-[1.5px] border-dashed border-line p-6' }, halyard([{ letter: 'g', title: 'Golf' }, { letter: 'a', title: 'Alfa' }, { letter: 'd', title: 'Delta' }], { height: 74, flagH: 28, labels: false }),
      h('p', { class: 'text-[15px] text-muted' }, 'Nothing wired up yet. Pick a tool below and its events start arriving as threads.')));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type === 'message.created' || e.type === 'agent.updated')) return refresh(); } };
}

// ---- Slack, Teams and Outlook ----------------------------------------------------------------------
// Secrets go into the server's encrypted vault and never come back; the console only learns which are set.

function chatLine(i) {
  const o = i.options || {};
  const missing = Object.entries(i.vault || {}).filter(([, set]) => !set).map(([k]) => VAULT_LABELS[k]);
  if (missing.length) return `Not finished: paste the ${missing.join(' and ')}.`;
  if (i.kind === 'outlook') return o.pings || o.digest_hour != null ? `Emails you ${[o.pings ? 'pings' : null, o.digest_hour != null ? `a digest at ${String(o.digest_hour).padStart(2, '0')}:00` : null].filter(Boolean).join(' and ')}.` : 'Ready. Turn on pings or a digest in Settings.';
  const where = i.kind === 'slack' && o.team ? ` in ${o.team}` : '';
  const linked = o.owner ? `Linked to ${o.owner_name || 'you'}${where}.` : `Not linked yet${where}: get a link code so it knows which account is you.`;
  const answers = o.answerer ? ` @${o.answerer} answers when nobody is mentioned.` : ' Mention an agent to wake it.';
  return `${linked}${answers}${o.review ? ' Agents’ posts wait for you.' : ''}`;
}
const VAULT_LABELS = { bot_token: 'bot token', signing_secret: 'signing secret', workflow_url: 'workflow URL', hmac_secret: 'security token' };

function chatCard(i, refresh) {
  return h('div', { class: `panel flex gap-5 p-5 ${i.paused ? 'border-signal-yellow' : ''}` },
    h('div', { class: 'hidden w-[56px] shrink-0 flex-col items-center gap-1.5 sm:flex' }, agentFlag(i.agent, 36), h('span', { class: 'text-[12px] text-faint' }, NAMES[letterFor(i.agent)])),
    h('div', { class: 'min-w-0 flex-1 space-y-3' },
      h('div', { class: 'flex flex-wrap items-baseline gap-x-2' }, h('h2', { class: 'wide text-[19px] font-bold' }, i.name), i.name === KINDS[i.kind].label ? null : h('span', { class: 'meta' }, KINDS[i.kind].label),
        i.paused ? h('span', { class: 'chip st-review' }, 'paused') : null),
      h('p', { class: 'text-[14.5px]' }, chatLine(i)),
      h('p', { class: `text-[14px] ${i.last_event_at ? '' : 'text-muted'}` }, i.last_event_at ? `Last: ${i.last_event} (${ago(i.last_event_at)}).` : 'Nothing has come through yet.'),
      h('div', { class: 'flex flex-wrap gap-2' },
        h('button', { class: 'btn btn-sm', onclick: () => chatSetupModal(i, refresh) }, 'Set up'),
        h('button', { class: 'btn btn-sm', onclick: () => chatSettingsModal(i, refresh) }, 'Settings'),
        h('button', { class: 'btn btn-sm', onclick: async () => { if (await attempt(() => api(`/integrations/${i.id}/test`, { method: 'POST' }))) toast(`Test sent to ${KINDS[i.kind].label}.`); } }, 'Send test'),
        h('button', { class: 'btn btn-sm', onclick: async () => { await attempt(() => api(`/integrations/${i.id}`, { method: 'PATCH', body: { paused: !i.paused } })); refresh(); } }, i.paused ? 'Resume' : 'Pause'),
        h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (!confirm(`Remove ${i.name}? Its secrets are deleted and nothing more goes to ${KINDS[i.kind].label}. Threads stay.`)) return; await attempt(() => api(`/integrations/${i.id}`, { method: 'DELETE' })); refresh(); } }, 'Remove'))));
}

function addChatModal(kind, onDone) {
  const name = h('input', { class: 'input', value: kind === 'outlook' ? 'Outlook' : 'Backbone', id: 'integration-name' });
  const close = modal(`Connect ${KINDS[kind].label}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/integrations', { method: 'POST', body: { kind, name: name.value } }));
    if (r) { close(); onDone?.(); refreshRail(); chatSetupModal(r, onDone); }
  } }, h('p', { class: 'text-[15px] text-muted' }, KINDS[kind].blurb),
  field(kind === 'slack' ? 'App name (what people see in Slack)' : kind === 'teams' ? 'Name (what you @mention in Teams)' : 'Name', name),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Next: set it up'))));
}

function secretInput(placeholder, set) {
  return h('input', { class: 'input font-mono text-[13.5px]', type: 'password', autocomplete: 'off', spellcheck: 'false', placeholder: set ? 'Saved. Paste a new one to replace it.' : placeholder });
}

function chatSetupModal(i, onDone) {
  const step = (n, title, ...body) => h('li', { class: 'space-y-2.5 border-t-[1.5px] border-line pt-4 first:border-0 first:pt-0' },
    h('h3', { class: 'wide text-[15.5px] font-bold' }, `${n}. ${title}`), ...body);
  const p = (...parts) => h('p', { class: 'text-[14.5px]' }, ...parts);
  const b = (t) => h('b', { class: 'font-semibold' }, t);
  const c = (t) => h('code', { class: 'rounded-[4px] bg-field px-1 font-mono text-[13px]' }, t);
  const v = i.vault || {};
  const inputs = {};
  const saveVault = async (fields) => {
    const body = Object.fromEntries(fields.map((f) => [f, inputs[f].value.trim()]).filter(([, val]) => val));
    if (!Object.keys(body).length) return toast('Paste something first.', 'error');
    const r = await attempt(() => api(`/integrations/${i.id}/vault`, { method: 'PUT', body }));
    if (r) { fields.forEach((f) => { inputs[f].value = ''; inputs[f].placeholder = 'Saved. Paste a new one to replace it.'; }); toast('Saved and checked.'); onDone?.(); Object.assign(i, r); }
  };
  const vaultForm = (fields, labels, button = 'Save') => {
    fields.forEach((f, n) => { inputs[f] = secretInput(labels[n][1], v[f]); });
    return h('form', { class: 'space-y-3', onsubmit: (e) => { e.preventDefault(); saveVault(fields); } },
      fields.map((f, n) => field(labels[n][0], inputs[f])),
      h('button', { class: 'btn btn-primary btn-sm', type: 'submit' }, button));
  };
  const codeBox = h('div');
  const linkStep = (how) => [p(how), h('button', { class: 'btn btn-sm', onclick: async () => {
    const r = await attempt(() => api(`/integrations/${i.id}/link`, { method: 'POST' }));
    if (r) codeBox.replaceChildren(h('div', { class: 'mt-1 rounded-[6px] bg-field px-3 py-2.5' }, h('div', { class: 'font-mono text-[22px] font-bold tracking-[0.12em]' }, r.code), h('p', { class: 'meta mt-1' }, `${r.how}. Works once, for ${r.minutes} minutes.`)));
  } }, 'Get a link code'), codeBox];
  const localhost = /^http:\/\/(localhost|127\.)/.test(i.url) ? h('p', { class: 'rounded-[6px] bg-signal-yellow px-3 py-2 text-[14px] text-[#121318]' }, `This server’s address is localhost, which ${KINDS[i.kind].label} can’t reach. Set BACKBONE_PUBLIC_URL to your public https address first.`) : null;

  let steps;
  if (i.kind === 'slack') {
    const manifest = JSON.stringify(i.manifest, null, 2);
    steps = [
      step(1, 'Create the Slack app', p('Open ', h('a', { class: 'font-semibold text-signal underline', href: 'https://api.slack.com/apps?new_app=1', target: '_blank', rel: 'noopener' }, 'api.slack.com/apps'), ', choose ', b('Create New App → From a manifest'), ', pick your workspace and paste this. It asks for only what Backbone uses.'),
        h('textarea', { class: 'input h-40 font-mono text-[12.5px]', readonly: true }, manifest),
        h('button', { class: 'btn btn-sm', type: 'button', onclick: async (e) => { await navigator.clipboard.writeText(manifest); e.target.textContent = 'Copied'; } }, 'Copy manifest')),
      step(2, 'Install it and paste two secrets', p(b('Install App → Install to Workspace'), ', then copy the ', b('Bot User OAuth Token'), '. The ', b('Signing Secret'), ' is under Basic Information. Backbone checks the token with Slack before saving.'),
        vaultForm(['bot_token', 'signing_secret'], [['Bot User OAuth Token', 'xoxb-…'], ['Signing Secret', '32 hex characters']])),
      step(3, 'Link your own Slack account', ...linkStep('So Backbone knows which Slack account is you: only you can approve, send back, or DM agents.')),
      step(4, 'Use it', p('Invite it to a channel (', c('/invite @' + i.name), ') and mention it: the thread comes to Backbone and the agent’s replies go back. DM it to talk to your crew privately. On any message, ', b('⋯ → Send to Backbone'), ' brings it in.')),
    ];
  } else if (i.kind === 'teams') {
    steps = [
      step(1, 'Replies and pings: a workflow', p('In Teams open ', b('Workflows'), ' and start from the template ', b('Send webhook alerts to a channel'), ' (its trigger is ', b('When a Teams webhook request is received'), '). Pick the channel, save, and copy the URL it shows. Backbone posts Adaptive Cards, which that template expects.'),
        vaultForm(['workflow_url'], [['Workflow URL', 'https://…']])),
      step(2, 'Requests from Teams: an outgoing webhook', p('In the team: ', b('⋯ → Manage team → Apps → Create an outgoing webhook'), '. Name: ', c(i.name), '. Callback URL:'), copyable(i.url),
        p('Teams then shows a security token once. Paste it here: Backbone checks every request against it.'),
        vaultForm(['hmac_secret'], [['Security token', 'base64 string']])),
      step(3, 'Link your own account', ...linkStep('So Backbone knows which Microsoft account is you. Only you, and people you allow in Settings, can wake agents from Teams.')),
      step(4, 'Use it', p('In that team, ', c(`@${i.name} summarise this week’s blockers`), ' starts a Backbone thread; Teams shows the first answer right away, and the agent’s replies arrive through the workflow.'),
        h('p', { class: 'meta' }, 'Outgoing webhooks work in channels of the team they’re made in, not in chats. If your organization blocks them, step 1 still gives you pings and replies.')),
    ];
  } else {
    steps = [
      step(1, 'A workflow that emails you', p('In ', b('Power Automate'), ' (or Teams ', b('Workflows'), '), make an instant flow with the trigger ', b('When a Teams webhook request is received'), ' (or ', b('When an HTTP request is received'), ' if you have Premium), then ', b('Send an email (V2)'), ' to yourself.'),
        p('Subject: ', c("triggerBody()?['subject']"), '. Body: ', c("triggerBody()?['html']"), '. Save and copy the trigger’s URL.'),
        vaultForm(['workflow_url'], [['Workflow URL', 'https://…']])),
      step(2, 'Choose what to send', p('In ', b('Settings'), ', turn on pings (when an agent asks for you and you haven’t read it) and pick an hour for the daily digest. ', b('Send test'), ' checks the whole path.')),
    ];
  }
  modal(`Set up ${i.name}`, h('div', { class: 'space-y-5' }, localhost, h('ol', { class: 'space-y-5' }, steps),
    h('a', { class: 'inline-block text-[14px] font-semibold text-signal underline decoration-2 underline-offset-2', href: `#/help/${i.kind === 'outlook' ? 'teams' : i.kind}` }, 'Full guide and security notes')), { wide: true });
}

function chatSettingsModal(i, onDone) {
  const o = i.options || {};
  const outlook = i.kind === 'outlook';
  const name = h('input', { class: 'input', value: i.name });
  const answerer = h('select', { class: 'input' }, h('option', { value: '' }, 'Nobody: mention an agent to wake it'),
    S.agents.filter((a) => a.kind === 'agent' && a.is_active).map((a) => h('option', { value: a.id, selected: a.id === o.answerer }, `${a.name} (@${a.id})`)));
  const allow = h('textarea', { class: 'input min-h-[70px] font-mono text-[13.5px]', placeholder: i.kind === 'slack' ? 'U0123ABCD, U0456EFGH' : 'Microsoft object ids' }, (o.allow || []).join('\n'));
  const check = (on) => h('input', { type: 'checkbox', class: 'size-4 accent-[var(--blue)]', checked: Boolean(on) });
  const review = check(o.review);
  const pings = check(o.pings);
  const hour = h('select', { class: 'input' }, h('option', { value: '' }, 'No digest'),
    Array.from({ length: 24 }, (_, n) => h('option', { value: String(n), selected: o.digest_hour === n }, `${String(n).padStart(2, '0')}:00`)));
  const tz = o.tz || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  const row = (box, label, note) => h('label', { class: 'flex items-start gap-2.5' }, box, h('span', null, h('span', { class: 'text-[14.5px] font-medium' }, label), note ? h('span', { class: 'meta block' }, note) : null));
  const close = modal(`${i.name} settings`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const body = { pings: pings.checked, digest_hour: hour.value === '' ? null : Number(hour.value), tz };
    if (!outlook) Object.assign(body, { answerer: answerer.value || null, review: review.checked, allow: allow.value.split(/[\s,]+/).filter(Boolean) });
    if (name.value.trim() && name.value.trim() !== i.name && !(await attempt(() => api(`/integrations/${i.id}`, { method: 'PATCH', body: { name: name.value.trim() } })))) return;
    if (await attempt(() => api(`/integrations/${i.id}/chat`, { method: 'PATCH', body }))) { close(); onDone?.(); }
  } }, field('Name', name),
  outlook ? null : field('Answers when nobody is mentioned', answerer),
  outlook ? null : field('Others who may wake agents', allow),
  outlook ? null : h('p', { class: 'meta -mt-2' }, i.kind === 'slack' ? 'Slack member ids (profile → ⋯ → Copy member ID). Everyone else can reply in threads you started, but can’t wake anyone.' : 'Their Microsoft (Entra) object ids. Everyone else can reply in threads you started, but can’t wake anyone.'),
  outlook ? null : row(review, 'Approve agents’ posts before they go out', 'They wait in Needs you (and your Slack DM) until you send, edit or discard them.'),
  row(pings, 'Ping me when an agent needs me', `If you haven’t read it in Backbone within a minute. At most one per thread every 15 minutes.`),
  h('div', { class: 'grid gap-3 sm:grid-cols-2' }, field('Daily digest', hour), h('div', { class: 'meta self-end pb-2.5' }, `Your time zone: ${tz}`)),
  o.owner && !outlook ? h('div', { class: 'flex items-center justify-between gap-3 rounded-[6px] bg-field px-3 py-2.5' }, h('span', { class: 'text-[14px]' }, `Linked to ${o.owner_name || o.owner}`),
    h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: async () => { if (!confirm('Unlink? Nobody can approve or wake agents from chat until you link again.')) return; if (await attempt(() => api(`/integrations/${i.id}/link`, { method: 'DELETE' }))) { close(); onDone?.(); } } }, 'Unlink')) : null,
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))));
}

function editIntegrationModal(i, onDone) {
  const phone = i.kind === 'capture';
  const name = h('input', { class: 'input', value: i.name });
  const notify = notifyPicker(i.notify);
  const agents = phone ? agentPicker(i.agents) : null;
  const close = modal(`Edit ${i.name}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const body = { name: name.value, notify: notify.value(), ...(phone ? { agents: agents.value() } : {}) };
    if (await attempt(() => api(`/integrations/${i.id}`, { method: 'PATCH', body }))) { close(); onDone?.(); if (phone) toast('Saved. Open the phone link again so the phone knows who it can address.'); }
  } }, field('Name', name),
  phone ? h('div', null, h('span', { class: 'label' }, 'Ideas can be addressed to'), agents) : null,
  h('div', null, h('span', { class: 'label' }, phone ? 'Notify on every idea' : 'Notify when a thread starts or something fails'), notify),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))));
}

// ---- Playbooks ----------------------------------------------------------------------------------------

const stepLabel = (title) => title.split(':')[0].replace('{goal}', '').trim() || title;
const stepChip = (st) => (st === 'waiting' ? h('span', { class: 'chip text-muted' }, 'waiting') : statusChip(st));

function runCard(run, onDone) {
  const done = run.steps.filter((s) => s.status === 'done').length;
  return h('div', { class: 'panel p-4 sm:p-5' },
    h('div', { class: 'flex flex-wrap items-start gap-x-4 gap-y-2' },
      h('div', { class: 'min-w-[min(100%,260px)] flex-1' },
        h('div', { class: 'meta' }, `${run.name} · started ${ago(run.created_at)} · ${done} of ${run.steps.length} done`),
        h('a', { class: 'mt-0.5 block text-[17px] font-semibold hover:underline', href: `#/threads/${run.thread_id}` }, run.goal)),
      run.status === 'running' ? h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
        if (!confirm(`Cancel “${run.goal}”? Open steps are cancelled; finished work stays.`)) return;
        if (await attempt(() => api(`/playbook-runs/${run.id}/cancel`, { method: 'POST' }))) onDone();
      } }, 'Cancel') : statusChip(run.status)),
    h('ol', { class: 'mt-4 grid gap-2 sm:grid-cols-2 lg:grid-cols-4' }, run.steps.map((st, i) => h('li', { class: `rounded-[6px] border border-line px-3 py-2.5 ${st.status === 'waiting' ? 'opacity-70' : ''}` },
      h('div', { class: 'flex items-center gap-2' }, h('span', { class: 'meta tabular-nums' }, `${i + 1}`), stepChip(st.status)),
      st.task_id ? h('a', { class: 'mt-1.5 block truncate text-[14.5px] font-semibold hover:underline', href: `#/tasks/${st.task_id}`, title: st.title }, stepLabel(st.title))
        : h('div', { class: 'mt-1.5 truncate text-[14.5px] font-semibold', title: st.title }, stepLabel(st.title)),
      h('div', { class: 'meta mt-1 flex items-center gap-1.5' }, agentFlag(st.agent, 10), who(st.agent))))));
}

function playbookCard(pb, refresh) {
  return h('div', { class: 'panel flex flex-col p-4 sm:p-5' },
    h('div', { class: 'flex items-baseline gap-2' }, h('h3', { class: 'wide text-[16px] font-bold' }, pb.name), pb.builtin ? h('span', { class: 'chip text-muted' }, 'built in') : null),
    pb.description ? h('p', { class: 'mt-1 text-[14.5px] text-muted' }, pb.description) : null,
    h('p', { class: 'mt-3 text-[14px]' }, pb.steps.map((st) => stepLabel(st.title)).join(' → ')),
    h('div', { class: 'meta mt-1' }, pb.roles.length ? `Needs: ${pb.roles.join(', ')}` : 'All steps are yours'),
    h('div', { class: 'mt-4 flex flex-wrap gap-2 pt-1' },
      h('button', { class: 'btn btn-primary btn-sm', onclick: () => runPlaybookModal(pb) }, 'Run'),
      pb.builtin ? h('button', { class: 'btn btn-ghost btn-sm', onclick: () => playbookModal({ ...pb, name: `${pb.name} (mine)` }, null, refresh) }, 'Copy and edit')
        : [h('button', { class: 'btn btn-ghost btn-sm', onclick: () => playbookModal(pb, pb.id, refresh) }, 'Edit'),
          h('button', { class: 'btn btn-danger btn-sm', onclick: async () => { if (confirm(`Delete the ${pb.name} playbook? Runs already going carry on.`) && await attempt(() => api(`/playbooks/${pb.id}`, { method: 'DELETE' }))) refresh(); } }, 'Delete')]));
}

function runPlaybookModal(pb) {
  const goal = h('input', { class: 'input', required: true, maxlength: 200, placeholder: pb.id === 'fix-bug' ? 'Checkout fails for EU cards' : 'Dark mode for the console', id: 'run-goal' });
  const notes = h('textarea', { class: 'input', rows: 3, placeholder: 'Optional: links, constraints, what done looks like. Every first step gets this.', id: 'run-notes' });
  const agents = S.agents.filter((a) => a.kind === 'agent' && a.is_active);
  const roles = Object.fromEntries(pb.roles.map((r, i) => [r, h('select', { class: 'input', id: `run-role-${r}` }, agents.map((a, j) => h('option', { value: a.id, selected: j === i % Math.max(1, agents.length) }, `${a.name} (@${a.id})`)))]));
  const close = modal(`Run: ${pb.name}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const body = { goal: goal.value, notes: notes.value, roles: Object.fromEntries(Object.entries(roles).map(([r, el]) => [r, el.value])) };
    const run = await attempt(() => api(`/playbooks/${pb.id}/run`, { method: 'POST', body }));
    if (run) { close(); toast('Under way. The first steps are with their agents.'); location.hash = `#/threads/${run.thread_id}`; }
  } }, field('What it’s for', goal),
  pb.roles.length && !agents.length ? h('p', { class: 'text-[14.5px] font-semibold' }, 'Add an agent in Crew first: this playbook needs someone for each role.') : null,
  pb.roles.length ? h('div', { class: 'grid gap-4 sm:grid-cols-2' }, pb.roles.map((r) => field(`Who plays ${r}`, roles[r]))) : null,
  field('Notes', notes),
  h('ol', { class: 'space-y-1 rounded-[6px] bg-field px-4 py-3 text-[14px]' }, pb.steps.map((st, i) => h('li', null, h('b', { class: 'font-semibold' }, `${i + 1}. ${stepLabel(st.title)}`), h('span', { class: 'text-muted' }, ` · ${st.role === 'owner' ? 'you' : st.role}${st.after.length ? `, after ${st.after.map((k) => stepLabel(pb.steps.find((x) => x.key === k)?.title || k)).join(' and ')}` : ''}`)))),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit', disabled: pb.roles.length > 0 && !agents.length }, 'Start'))), { wide: true });
}

// The step editor keeps its own row ids, so "after" survives renaming and reordering; keys are made on save.
function playbookModal(pb, id, onDone) {
  let next = 0;
  const rows = (pb?.steps || [{ title: '', role: '', after: [], required_output: '', description: '' }]).map((st) => ({ ...st, rid: next++ }));
  const ridOf = Object.fromEntries(rows.filter((r) => r.key).map((r) => [r.key, r.rid]));
  for (const r of rows) r.after = new Set((r.after || []).map((k) => ridOf[k]).filter((x) => x !== undefined));
  const name = h('input', { class: 'input', required: true, maxlength: 120, value: pb?.name || '', id: 'pb-name' });
  const desc = h('input', { class: 'input', maxlength: 2000, value: pb?.description || '', placeholder: 'One line on when to use it', id: 'pb-desc' });
  const list = h('div', { class: 'space-y-3' });
  const roleList = h('datalist', { id: 'pb-roles' }, ['owner', 'builder', 'reviewer', 'writer', 'researcher'].map((r) => h('option', { value: r })));
  function paint() {
    list.replaceChildren(...rows.map((r, i) => {
      const input = (key, attrs) => { const el = h('input', { class: 'input', value: r[key] || '', ...attrs }); el.addEventListener('input', () => { r[key] = el.value; if (key === 'title') paintAfter(); }); return el; };
      const afterBox = h('div', { class: 'flex flex-wrap gap-x-4 gap-y-1' });
      function paintAfter() {
        afterBox.replaceChildren(...(i ? rows.slice(0, i).map((e) => {
          const box = h('input', { type: 'checkbox', checked: r.after.has(e.rid), class: 'size-4 accent-[var(--blue)]' });
          box.addEventListener('change', () => (box.checked ? r.after.add(e.rid) : r.after.delete(e.rid)));
          return h('label', { class: 'flex items-center gap-1.5 text-[14px]' }, box, e.title ? stepLabel(e.title) : `Step ${rows.indexOf(e) + 1}`);
        }) : [h('span', { class: 'meta' }, 'Starts right away')]));
      }
      paintAfter();
      return h('div', { class: 'rounded-[6px] border border-line p-3' },
        h('div', { class: 'flex items-center justify-between' }, h('span', { class: 'label mb-0' }, `Step ${i + 1}`),
          rows.length > 1 ? h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: () => { rows.splice(i, 1); for (const o of rows) o.after.delete(r.rid); paint(); } }, 'Remove') : null),
        h('div', { class: 'mt-2 grid gap-3 sm:grid-cols-[1fr_180px]' },
          field('Title ({goal} is filled in)', input('title', { required: true, maxlength: 160, placeholder: 'Draft: {goal}' })),
          field('Who', input('role', { required: true, maxlength: 40, list: 'pb-roles', placeholder: 'writer, or owner' }))),
        h('div', { class: 'mt-3' }, field('What done looks like', input('required_output', { maxlength: 1000, placeholder: 'Optional: the output this step must hand over' }))),
        h('div', { class: 'mt-3' }, h('span', { class: 'label' }, 'Waits for'), afterBox));
    }));
  }
  paint();
  const close = modal(id ? `Edit ${pb.name}` : 'New playbook', h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const used = new Set();
    const keyOf = {};
    for (const r of rows) {
      let k = r.key || slug(r.title.replace('{goal}', '')).slice(0, 40) || 'step';
      for (let n = 2; used.has(k); n++) k = `${(r.key || slug(r.title)).slice(0, 36)}-${n}`;
      used.add(k); keyOf[r.rid] = k;
    }
    const steps = rows.map((r, i) => ({ key: keyOf[r.rid], title: r.title, role: r.role, required_output: r.required_output || '', description: r.description || '',
      after: rows.slice(0, i).filter((e) => r.after.has(e.rid)).map((e) => keyOf[e.rid]) }));
    const saved = await attempt(() => api(id ? `/playbooks/${id}` : '/playbooks', { method: id ? 'PUT' : 'POST', body: { name: name.value, description: desc.value, steps } }));
    if (saved) { close(); toast('Playbook saved.'); onDone?.(); }
  } }, field('Name', name), field('Description', desc), roleList,
  h('p', { class: 'text-[14px] text-muted' }, 'Each step becomes a task for whoever plays its role when you run it. A step starts once every step it waits for is done, with their outputs in its task. “owner” means you.'),
  list,
  h('div', { class: 'flex flex-wrap justify-between gap-2' },
    h('button', { class: 'btn', type: 'button', onclick: () => { rows.push({ title: '', role: '', after: new Set(rows.length ? [rows[rows.length - 1].rid] : []), required_output: '', description: '', rid: next++ }); paint(); } }, 'Add step'),
    h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))), { wide: true });
}

async function playbooksView(main) {
  const body = h('div');
  main.replaceChildren(page(header('Playbooks', { sub: 'Chains of work you run again and again. Say what it’s for and who does each part; each step starts when the ones before it are done, with their output in hand.',
    actions: [h('button', { class: 'btn btn-primary', onclick: () => playbookModal(null, null, refresh) }, 'New playbook')] }), body));
  async function refresh() {
    const [{ playbooks }, { runs }] = await Promise.all([api('/playbooks'), api('/playbook-runs', { query: { limit: 30 } })]);
    const running = runs.filter((r) => r.status === 'running');
    const finished = runs.filter((r) => r.status !== 'running').slice(0, 8);
    body.replaceChildren(...[
      section('Running', running.length ? `${running.length}` : null, running.length ? h('div', { class: 'mt-4 space-y-3' }, running.map((r) => runCard(r, refresh))) : empty('Nothing running. Pick a playbook below.')),
      section('Playbooks', null, h('div', { class: 'mt-4 grid gap-3 md:grid-cols-2' }, playbooks.map((pb) => playbookCard(pb, refresh)))),
      finished.length ? section('Finished', null, finished.map((r) => h('a', { href: `#/threads/${r.thread_id}`, class: 'row flex flex-wrap items-center gap-x-4 gap-y-1 py-3 hover:bg-field' },
        statusChip(r.status), h('span', { class: 'min-w-0 flex-1 truncate text-[15px] font-semibold' }, r.goal), h('span', { class: 'meta' }, `${r.name} · ${ago(r.finished_at || r.created_at)}`)))) : null,
    ].filter(Boolean));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type.startsWith('playbook') || e.type.startsWith('task.'))) return refresh(); } };
}

// ---- Usage --------------------------------------------------------------------------------------------

const usd = (n) => (n >= 100 ? `$${Math.round(n).toLocaleString()}` : n >= 0.1 ? `$${n.toFixed(2)}` : n > 0 ? `$${n.toFixed(n < 0.01 ? 4 : 3)}` : '$0');
const tokensOf = (r) => r.input_tokens + r.output_tokens + r.cache_read_tokens + r.cache_write_tokens;
const shortDay = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });

function stat(label, value, sub) {
  return h('div', { class: 'panel p-4' }, h('div', { class: 'meta' }, label), h('div', { class: 'mt-1 text-[26px] font-semibold tabular-nums' }, value), sub ? h('div', { class: 'meta mt-1' }, sub) : null);
}

function svgNode(tag, attrs = {}, ...kids) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, v);
  for (const k of kids.flat(Infinity)) if (k) el.append(k);
  return el;
}

// One series of columns from a single baseline: daily spend (or tokens when nothing is priced).
function dayChart(days, { value, format, budget }) {
  // Drawn at the width it will show at, so labels stay 11px on a phone.
  const W = Math.max(300, Math.min(920, window.innerWidth - 40)), H = W < 600 ? 160 : 200, top = 16, bottom = 26, left = 4, right = budget ? 84 : 4;
  const max = Math.max(budget || 0, ...days.map(value)) || 1;
  const slot = (W - left - right) / days.length;
  const barW = Math.max(2, Math.min(24, slot - 2));
  const y = (v) => top + (H - top - bottom) * (1 - v / max);
  const tip = h('div', { class: 'pointer-events-none absolute z-10 hidden rounded-[6px] border border-line bg-bg px-2.5 py-1.5 shadow-lg', role: 'status' });
  const show = (d, x) => {
    tip.replaceChildren(h('div', { class: 'text-[15px] font-semibold tabular-nums' }, format(value(d))), h('div', { class: 'meta' }, `${shortDay(d.key)} · ${kilo(tokensOf(d))} tokens`));
    tip.style.left = `${(x / W) * 100}%`;
    tip.style.top = '0';
    tip.style.transform = x > W * 0.75 ? 'translateX(-100%)' : 'translateX(8px)';
    tip.classList.remove('hidden');
  };
  const hide = () => tip.classList.add('hidden');
  const marks = days.map((d, i) => {
    const v = value(d);
    const x = left + i * slot + (slot - barW) / 2;
    const yt = y(v);
    const hgt = Math.max(0, H - bottom - yt);
    const r = Math.min(4, hgt, barW / 2);
    const path = hgt > 0 ? `M${x},${H - bottom} V${yt + r} Q${x},${yt} ${x + r},${yt} H${x + barW - r} Q${x + barW},${yt} ${x + barW},${yt + r} V${H - bottom} Z` : '';
    const hit = svgNode('rect', { class: 'bar-hit', x: left + i * slot, y: top, width: slot, height: H - top - bottom, tabindex: 0, 'aria-label': `${shortDay(d.key)}: ${format(v)}` });
    hit.addEventListener('pointerenter', () => show(d, x + barW / 2));
    hit.addEventListener('focus', () => show(d, x + barW / 2));
    hit.addEventListener('pointerleave', hide);
    hit.addEventListener('blur', hide);
    return [hit, path ? svgNode('path', { class: 'bar', d: path }) : null];
  });
  const labelAt = (i, anchor) => svgNode('text', { class: 'chart-label', x: left + i * slot + slot / 2, y: H - 8, 'text-anchor': anchor }, document.createTextNode(shortDay(days[i].key)));
  const ref = budget ? [svgNode('line', { class: 'chart-ref', x1: left, x2: W - right + 6, y1: y(budget), y2: y(budget) }),
    svgNode('text', { class: 'chart-label', x: W - right + 10, y: y(budget) + 4 }, document.createTextNode(`Budget ${format(budget)}`))] : [];
  const svg = svgNode('svg', { viewBox: `0 0 ${W} ${H}`, class: 'block h-auto w-full', role: 'img', 'aria-label': 'Per day' },
    svgNode('line', { class: 'chart-grid', x1: left, x2: W - right, y1: H - bottom, y2: H - bottom }), marks, ref,
    labelAt(0, 'start'), days.length > 2 ? labelAt(Math.floor(days.length / 2), 'middle') : null, labelAt(days.length - 1, 'end'));
  return h('div', { class: 'relative' }, svg, tip);
}

function priceModal(model, current, onDone) {
  const num = (v, id) => h('input', { class: 'input tabular-nums', type: 'number', min: 0, step: 'any', value: v ?? '', id, required: true });
  const fields = { input: num(current?.input, 'price-input'), output: num(current?.output, 'price-output'), cache_read: num(current?.cache_read, 'price-cache-read'), cache_write: num(current?.cache_write, 'price-cache-write') };
  const close = modal(`Price for ${model || 'unnamed model'}`, h('form', { class: 'space-y-4', onsubmit: async (e) => {
    e.preventDefault();
    const body = { model, ...Object.fromEntries(Object.entries(fields).map(([k, el]) => [k, Number(el.value)])) };
    if (await attempt(() => api('/usage/prices', { method: 'PUT', body }))) { close(); onDone(); }
  } }, h('p', { class: 'text-[14.5px] text-muted' }, 'US dollars per million tokens, from your provider’s price page.'),
  h('div', { class: 'grid grid-cols-2 gap-3' }, field('Input', fields.input), field('Output', fields.output), field('Cache read', fields.cache_read), field('Cache write', fields.cache_write)),
  h('div', { class: 'flex justify-end gap-2' },
    current?.custom ? h('button', { class: 'btn btn-ghost', type: 'button', onclick: async () => { if (await attempt(() => api(`/usage/prices/${encodeURIComponent(model)}`, { method: 'DELETE' }))) { close(); onDone(); } } }, 'Use the list price') : null,
    h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))));
}

function otelHelp() {
  const url = `${location.origin}/api/v1/otlp/v1/metrics`;
  const bash = ['export CLAUDE_CODE_ENABLE_TELEMETRY=1', 'export OTEL_METRICS_EXPORTER=otlp', 'export OTEL_EXPORTER_OTLP_METRICS_PROTOCOL=http/json',
    `export OTEL_EXPORTER_OTLP_METRICS_ENDPOINT=${url}`, 'export OTEL_EXPORTER_OTLP_METRICS_HEADERS="Authorization=Bearer <agent token>"'].join('\n');
  const ps = ['$env:CLAUDE_CODE_ENABLE_TELEMETRY="1"', '$env:OTEL_METRICS_EXPORTER="otlp"', '$env:OTEL_EXPORTER_OTLP_METRICS_PROTOCOL="http/json"',
    `$env:OTEL_EXPORTER_OTLP_METRICS_ENDPOINT="${url}"`, '$env:OTEL_EXPORTER_OTLP_METRICS_HEADERS="Authorization=Bearer <agent token>"'].join('\n');
  const block = (title, text) => h('div', null, h('div', { class: 'mb-1 flex items-center justify-between' }, h('span', { class: 'meta' }, title),
    h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: async (e) => { await navigator.clipboard.writeText(text); e.target.textContent = 'Copied'; } }, 'Copy')),
    h('pre', { class: 'overflow-x-auto rounded-[6px] bg-[#121318] p-3 font-mono text-[12.5px] leading-normal text-[#eceef2]' }, text));
  return h('details', { class: 'panel mt-10 p-5' }, h('summary', { class: 'wide cursor-pointer text-[16px] font-bold' }, 'Count usage from Claude Code and other agents'),
    h('div', { class: 'mt-4 space-y-4 text-[14.5px]' },
      h('p', { class: 'text-muted' }, 'Wake-ups that run here are counted on their own. For Claude Code running on your machine, turn on its OpenTelemetry export before starting it, with that agent’s token. Its own cost figures land here every minute.'),
      block('macOS / Linux', bash), block('Windows PowerShell', ps),
      h('p', { class: 'text-muted' }, 'Anything else can POST to ', h('code', { class: 'font-mono' }, '/api/v1/usage'), ' with its token: model, input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, and cost_usd if it knows it.'),
      h('a', { class: 'inline-block font-semibold text-signal underline decoration-2 underline-offset-2', href: '#/help/usage' }, 'More in Help')));
}

async function usageView(main) {
  let days = Number(sessionStorage.getItem('backbone.usageDays')) || 30;
  const body = h('div');
  const picker = h('div', { class: 'flex gap-1' });
  const paintPicker = () => picker.replaceChildren(...[7, 30, 90].map((d) => h('button', { class: `btn btn-sm ${d === days ? 'btn-primary' : ''}`, 'aria-pressed': String(d === days), onclick: () => { days = d; sessionStorage.setItem('backbone.usageDays', d); paintPicker(); refresh(); } }, `${d} days`)));
  paintPicker();
  main.replaceChildren(page(header('Usage', { sub: 'What your agents spent, in one place. Costs are list-price estimates unless an agent reports its own.', actions: [picker] }), body));

  async function refresh() {
    const [u, { prices }, f] = await Promise.all([api('/usage', { query: { days } }), api('/usage/prices'), api('/insights/spend').catch(() => null)]);
    const priceOf = Object.fromEntries(prices.map((p) => [p.model, p]));
    const t = u.totals;
    const priced = t.cost_usd > 0;
    const inputAll = t.input_tokens + t.cache_read_tokens + t.cache_write_tokens;
    const runs = u.runs || {};
    const budget = u.daily_budget_usd;
    const budgetInput = h('input', { class: 'input w-[140px] tabular-nums', type: 'number', min: 0, step: 'any', value: budget ?? '', placeholder: 'No budget', id: 'usage-budget', 'aria-label': 'Daily budget in dollars' });
    const share = budget ? u.last_24h_usd / budget : 0;
    const meterColor = share >= 1 ? 'bg-signal-red' : share >= 0.8 ? 'bg-signal-yellow' : 'bg-chart';
    const meterFill = h('div', { class: `h-full rounded-full ${meterColor}` });
    meterFill.style.width = `${Math.min(100, share * 100)}%`; // set through the DOM: the CSP blocks style attributes
    const tableRow = (cells) => h('tr', null, cells.map(([v, num]) => h('td', { class: num ? 'num' : '' }, v)));
    const dayTable = h('table', { class: 'data mt-3' }, h('thead', null, h('tr', null, h('th', null, 'Day'), h('th', { class: 'num' }, 'Tokens'), h('th', { class: 'num' }, 'Spend'))),
      h('tbody', null, [...u.by_day].reverse().filter((d) => tokensOf(d)).map((d) => tableRow([[shortDay(d.key)], [kilo(tokensOf(d)), 1], [usd(d.cost_usd), 1]]))));
    body.replaceChildren(
      h('div', { class: 'grid grid-cols-2 gap-3 lg:grid-cols-4' },
        stat('Spend', usd(t.cost_usd), t.unpriced_tokens ? `+ ${kilo(t.unpriced_tokens)} tokens with no price` : `last ${days} days`),
        stat('Tokens', kilo(tokensOf(t)), `${kilo(inputAll)} in · ${kilo(t.output_tokens)} out`),
        stat('Saved by caching', usd(t.cache_saved_usd), inputAll ? `${Math.round((100 * t.cache_read_tokens) / inputAll)}% of input came from cache` : 'nothing cached yet'),
        stat('Wake-ups', String(runs.done || 0), `${runs.skipped || 0} skipped · ${runs.failed || 0} failed`)),
      f?.enough ? h('div', { class: 'mt-4 rounded-[6px] bg-field px-4 py-3 text-[15px]' },
        h('b', { class: 'font-semibold' }, `This month so far: ${usd(f.month_to_date)}. `),
        `At the recent pace of about ${usd(f.pace_per_day)} a day, it lands around ${usd(f.month_projected)}.`,
        f.near_budget ? h('b', { class: 'font-semibold text-signal-red' }, ' That pace is close to your daily budget.') : null,
        h('span', { class: 'meta mt-1 block' }, 'The pace weighs recent days most. A guide, not a promise.')) : '',
      section(priced ? 'Spend per day' : 'Tokens per day', null,
        tokensOf(t) ? h('div', { class: 'mt-4' }, dayChart(u.by_day, priced ? { value: (d) => d.cost_usd, format: usd, budget } : { value: tokensOf, format: (n) => `${kilo(n)} tokens` }),
          h('details', { class: 'mt-2' }, h('summary', { class: 'meta cursor-pointer' }, 'Show as table'), dayTable))
          : empty('Nothing yet. Wake-ups that run here count on their own; for agents running elsewhere, see the end of this page.')),
      section('Daily budget', null, h('div', { class: 'mt-4 flex flex-wrap items-center gap-x-6 gap-y-3' },
        h('form', { class: 'flex items-center gap-2', onsubmit: async (e) => { e.preventDefault(); if (await attempt(() => api('/usage/budget', { method: 'PUT', body: { daily_usd: budgetInput.value === '' ? null : Number(budgetInput.value) } }))) refresh(); } },
          h('span', { class: 'text-[15px]' }, '$'), budgetInput, h('button', { class: 'btn btn-sm', type: 'submit' }, 'Save')),
        h('div', { class: 'min-w-[220px] flex-1' },
          h('div', { class: 'text-[14.5px]' }, budget ? `${usd(u.last_24h_usd)} of ${usd(budget)} in the last 24 hours` : `${usd(u.last_24h_usd)} in the last 24 hours`),
          budget ? h('div', { class: 'mt-1.5 h-2 overflow-hidden rounded-full bg-field', role: 'meter', 'aria-valuemin': 0, 'aria-valuemax': budget, 'aria-valuenow': u.last_24h_usd, 'aria-label': 'Spend against budget' },
            meterFill) : null)),
        h('p', { class: 'meta mt-2' }, 'Once this mode’s spend over the last 24 hours reaches the budget, wake-ups wait until it drops. Each agent can have its own budget too, in Crew → Wake-ups.')),
      section('By agent', null, u.by_agent.length ? h('table', { class: 'data mt-3' },
        h('thead', null, h('tr', null, h('th', null, 'Agent'), h('th', { class: 'num' }, 'Wake-ups'), h('th', { class: 'num' }, 'Tokens'), h('th', { class: 'num' }, 'Saved by cache'), h('th', { class: 'num' }, 'Spend'))),
        h('tbody', null, u.by_agent.map((r) => tableRow([[h('span', null, h('b', { class: 'font-semibold' }, r.label || r.key), h('span', { class: 'meta ml-2' }, `@${r.key}`))], [String(r.runs), 1], [kilo(tokensOf(r)), 1], [usd(r.cache_saved_usd), 1], [r.unpriced_tokens && !r.cost_usd ? 'no price' : usd(r.cost_usd), 1]])))) : empty('No usage in this period.')),
      section('By model', `prices as of ${u.prices_as_of}`, u.by_model.length ? h('table', { class: 'data mt-3' },
        h('thead', null, h('tr', null, h('th', null, 'Model'), h('th', null, 'Price per million, in / out'), h('th', { class: 'num' }, 'Tokens'), h('th', { class: 'num' }, 'Spend'), h('th', null, ''))),
        h('tbody', null, u.by_model.map((r) => {
          const p = priceOf[r.key];
          return tableRow([[h('code', { class: 'font-mono text-[13.5px]' }, r.key || '(no model given)')], [p ? `$${p.input} / $${p.output}${p.custom ? ' (yours)' : ''}` : h('span', { class: 'font-semibold' }, 'No price, not in spend')],
            [kilo(tokensOf(r)), 1], [usd(r.cost_usd), 1], [h('button', { class: 'btn btn-ghost btn-sm', onclick: () => priceModal(r.key, p, refresh) }, p ? 'Edit price' : 'Set price')]]);
        }))) : empty('No usage in this period.')),
      u.by_task.length ? section('Most expensive tasks', null, h('table', { class: 'data mt-3' },
        h('thead', null, h('tr', null, h('th', null, 'Task'), h('th', { class: 'num' }, 'Tokens'), h('th', { class: 'num' }, 'Spend'))),
        h('tbody', null, u.by_task.map((r) => tableRow([[h('a', { class: 'hover:underline', href: `#/tasks/${r.key}` }, r.label || `#${r.key}`)], [kilo(tokensOf(r)), 1], [usd(r.cost_usd), 1]]))))) : '',
      otelHelp());
  }
  await refresh();
  return { refresh: (events) => { if (events?.some((e) => e.type === 'run.updated' && e.status !== 'running')) return refresh(); } };
}

// ---- Settings: who it's for, how much it does on its own, what it's learned, taking your work with you ---

const AUTONOMY = {
  ask: ['Ask me first', 'Everything comes to you. Agents’ posts to Slack or Teams channels wait for your OK, and nothing gets answered for you.'],
  routine: ['Handle the routine', 'Questions your standing orders already settle get answered for you, with an undo. A task that goes quiet gets one friendly nudge.'],
  more: ['Run with it', 'The same, but quiet tasks get nudged sooner (at the agent’s usual pace, not its slow one) and up to three times.'],
};
const AUTONOMY_SAID = { ask: 'Got it. Everything comes to you first.', routine: 'Got it. Routine stuff gets handled; the rest comes to you.', more: 'Got it. The crew runs with it.' };

function hours(n) {
  if (n < 1) return `${Math.max(1, Math.round(n * 60))} min`;
  if (n < 36) return `${n < 10 ? Math.round(n * 10) / 10 : Math.round(n)} h`;
  return `${Math.round(n / 24)} days`;
}

async function settingsView(main) {
  const body = h('div');
  main.replaceChildren(page(header('Settings', { sub: `For ${S.me?.mode?.name || 'this mode'}. Each mode keeps its own, so work and personal can run differently.`,
    actions: [h('button', { class: 'btn', onclick: modesModal }, 'Modes and pausing')] }), body));
  const knowledge = knowledgePanel();

  async function refresh() {
    const [st, auto, pace] = await Promise.all([api('/mode/settings'), api('/answers/settings').catch(() => null), api('/insights/pace').catch(() => ({ agents: [] }))]);
    S.profileOptions = st.profile_options;
    const noKey = auto && !auto.available;
    body.replaceChildren(
      section('Who’s this for?', st.profile_label,
        h('p', { class: 'mt-3 max-w-[62ch] text-[15px] text-muted' }, 'Picking one adds a few house rules for your agents and playbooks that fit. It never removes anything, and you can switch whenever.'),
        h('div', { class: 'mt-4 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3' }, st.profile_options.map((p) => profileChoice(p, p.id === st.profile, () => pickProfile(p.id, refresh)))),
        st.tips.length ? h('ul', { class: 'mt-4 space-y-1 text-[14.5px]' }, st.tips.map((t) => h('li', { class: 'flex gap-2' }, h('span', { class: 'text-signal' }, '→'), t))) : null),
      section('How much should it do on its own?', null,
        h('div', { class: 'mt-4 grid gap-2.5 sm:grid-cols-3', role: 'radiogroup', 'aria-label': 'Autonomy' }, Object.entries(AUTONOMY).map(([id, [label, blurb]]) => {
          const on = id === st.autonomy;
          return h('button', { class: `choice ${on ? 'on' : ''}`, role: 'radio', 'aria-checked': String(on), onclick: on ? null : async () => {
            if (await attempt(() => api('/mode/autonomy', { method: 'PUT', body: { autonomy: id } }))) { toast(AUTONOMY_SAID[id]); refresh(); }
          } }, h('span', { class: 'block font-semibold' }, label), h('span', { class: 'mt-0.5 block text-[14px] text-muted' }, blurb));
        })),
        h('p', { class: 'meta mt-3' }, noKey && st.autonomy !== 'ask'
          ? h('span', null, 'Answering for you needs an Anthropic key. ', S.me?.account ? h('a', { class: 'font-semibold text-signal underline decoration-2 underline-offset-2', href: '#/account' }, 'Add one on the Account page.') : 'Set BACKBONE_ANTHROPIC_API_KEY on the server.', ' Nudges work without one.')
          : 'Whatever you pick, agents never get your sign-in, and you can pause everything from Modes.')),
      section('What it’s picked up', null, paceTable(pace.agents)),
      section('Take your work with you', null, knowledge));
  }
  await refresh();
  return { refresh: (events) => { if (events?.some((e) => e.type === 'mode.updated' || e.type === 'answers.updated')) return refresh(); } };
}

function paceTable(agents) {
  if (!agents.length) return h('p', { class: 'empty mt-2' }, 'Nothing yet. Once agents finish a few tasks, Backbone learns how long they usually take, then uses that to spot stalls, guess finish times and suggest who should take new work.');
  return h('div', null,
    h('table', { class: 'data mt-3' },
      h('thead', null, h('tr', null, h('th', null, 'Agent'), h('th', { class: 'num' }, 'Usually done in'), h('th', { class: 'num' }, 'On a slow one'), h('th', { class: 'num' }, 'Finished'))),
      h('tbody', null, agents.map((a) => h('tr', null,
        h('td', null, h('span', { class: 'inline-flex items-center gap-2' }, agentFlag(a.agent, 12), `@${a.agent}`)),
        h('td', { class: 'num' }, a.enough ? hours(a.median_hours) : h('span', { class: 'text-muted' }, 'still learning')),
        h('td', { class: 'num' }, a.enough ? hours(a.p80_hours) : '—'),
        h('td', { class: 'num' }, a.samples))))),
    h('p', { class: 'meta mt-2' }, 'From tasks finished in the last 120 days. Plain stats, no AI calls, and it waits for five finished tasks before guessing. A task counts as stalled once it’s quiet for longer than the slow time.'));
}

const SOURCES = { backbone: 'a Backbone file', chatgpt: 'ChatGPT', claude: 'Claude' };

function knowledgePanel() {
  const withThreads = h('input', { type: 'checkbox', class: 'size-4 accent-[var(--blue)]', id: 'export-threads' });
  const exportUrl = (modes) => `/api/v1/export?${new URLSearchParams({ modes, threads: String(withThreads.checked), ws: S.ws })}`;
  const one = h('a', { class: 'btn btn-primary', download: '' }, 'Download this mode');
  const all = h('a', { class: 'btn', download: '' }, 'Download every mode');
  const setLinks = () => { one.href = exportUrl('current'); all.href = exportUrl('all'); };
  withThreads.addEventListener('change', setLinks);
  setLinks();
  const brief = h('a', { class: 'btn btn-ghost', download: 'backbone-brief.md', href: `/api/v1/export/brief?ws=${encodeURIComponent(S.ws)}` }, 'Download it');

  const file = h('input', { type: 'file', accept: '.zip,.json,application/zip,application/json', class: 'sr-only', id: 'import-file' });
  const result = h('div', { class: 'mt-4 empty:hidden', 'aria-live': 'polite' });
  async function upload(f, index = 0) {
    result.replaceChildren(h('p', { class: 'meta' }, `Reading ${f.name}…`));
    const res = await fetch(`/api/v1/import?mode_index=${index}`, { method: 'POST', credentials: 'same-origin', body: f,
      headers: { 'X-Requested-With': 'backbone', 'X-Backbone-Workspace': S.ws, 'Content-Type': 'application/octet-stream' } }).catch(() => null);
    const data = res ? await res.json().catch(() => ({})) : {};
    if (!res?.ok) { result.replaceChildren(); toast(data.detail || 'Couldn’t read that file. Check your connection and try again.', 'error'); return; }
    result.replaceChildren(importResult(data, (i) => upload(f, i)));
    refreshRail();
  }
  file.addEventListener('change', () => { const f = file.files[0]; file.value = ''; if (f) upload(f); });

  return h('div', { class: 'mt-4 space-y-8' },
    h('div', null,
      h('h3', { class: 'wide text-[16px] font-bold' }, 'Bring in your history'),
      h('p', { class: 'mt-1 max-w-[64ch] text-[15px] text-muted' }, 'Closed an account, or starting fresh somewhere? Upload the data export from ChatGPT or Claude (both offer one in their settings and email you a zip), or a Backbone file from another server. Conversations become notes your agents can search. Nothing is summarised and no AI is called; bring the same file in twice and nothing doubles up.'),
      h('div', { class: 'mt-3 flex flex-wrap items-center gap-2' }, file, h('label', { class: 'btn btn-primary cursor-pointer', for: 'import-file' }, 'Choose a file'), h('span', { class: 'meta' }, '.zip or .json, up to 300 MB')),
      result),
    h('div', null,
      h('h3', { class: 'wide text-[16px] font-bold' }, 'Hand a new AI the short version'),
      h('p', { class: 'mt-1 max-w-[64ch] text-[15px] text-muted' }, 'A one-page brief: how you like things done, what to know, what’s in progress and what just finished. Paste it into a new account’s custom instructions or first chat and it’s caught up.'),
      h('div', { class: 'mt-3 flex flex-wrap gap-2' }, h('button', { class: 'btn', onclick: copyBrief }, 'Copy the brief'), brief)),
    h('div', null,
      h('h3', { class: 'wide text-[16px] font-bold' }, 'Keep a copy of everything'),
      h('p', { class: 'mt-1 max-w-[64ch] text-[15px] text-muted' }, 'One file with your notes, standing orders, playbooks, tasks and who’s on the crew (never their keys). Bring it into any Backbone, here or on another server.'),
      h('label', { class: 'mt-3 flex items-center gap-2 text-[14.5px]' }, withThreads, 'Include thread messages (bigger file)'),
      h('div', { class: 'mt-3 flex flex-wrap gap-2' }, one, all)));
}

function importResult(r, again) {
  const from = SOURCES[r.source] || r.source;
  const lines = [h('p', { class: 'text-[15px]' }, h('b', { class: 'font-semibold' }, r.notes_added ? `Brought in ${r.notes_added} ${r.notes_added === 1 ? 'note' : 'notes'} from ${from}.` : `Nothing new in that file from ${from}.`),
    r.notes_already_here ? ` ${r.notes_already_here} ${r.notes_already_here === 1 ? 'was' : 'were'} already here.` : '',
    r.playbooks_added ? ` Plus ${r.playbooks_added} ${r.playbooks_added === 1 ? 'playbook' : 'playbooks'}.` : '',
    r.skipped ? ` Skipped ${r.skipped} empty or unreadable ${r.skipped === 1 ? 'item' : 'items'}.` : '')];
  if (r.modes_in_file.length > 1) {
    lines.push(h('div', { class: 'mt-2 flex flex-wrap items-center gap-2 text-[14.5px]' }, h('span', { class: 'text-muted' }, `That file has ${r.modes_in_file.length} modes; that was “${r.modes_in_file[0]}”. Bring in another here:`),
      r.modes_in_file.slice(1).map((name, i) => h('button', { class: 'btn btn-sm', onclick: () => again(i + 1) }, name))));
  }
  if (r.crew_to_add.length) {
    lines.push(h('p', { class: 'mt-2 text-[14.5px] text-muted' }, `It mentions crew you haven’t added here yet: ${listOf(r.crew_to_add.map((c) => `@${c.id}`))}. `,
      h('a', { class: 'font-semibold text-signal underline decoration-2 underline-offset-2', href: '#/crew' }, 'Add them on Crew'), ' and they can pick up where they left off.'));
  }
  if (r.notes_added) lines.push(h('a', { class: 'mt-2 inline-block font-semibold text-signal underline decoration-2 underline-offset-2', href: '#/context' }, r.notes_added === 1 ? 'See it in Notes' : 'See them in Notes'));
  return h('div', { class: 'rounded-[6px] border-l-[3px] border-signal bg-field px-4 py-3' }, lines);
}

// Copy the brief in the click itself where the browser allows it (Safari wants that), else show it to copy.
async function copyBrief() {
  const get = () => fetch(`/api/v1/export/brief?ws=${encodeURIComponent(S.ws)}`, { credentials: 'same-origin' }).then((r) => { if (!r.ok) throw new Error(r.statusText); return r.text(); });
  try {
    if (window.ClipboardItem && navigator.clipboard?.write) await navigator.clipboard.write([new ClipboardItem({ 'text/plain': get().then((t) => new Blob([t], { type: 'text/plain' })) })]);
    else await navigator.clipboard.writeText(await get());
    toast('Copied. Paste it into the new account’s instructions or first chat.');
  } catch {
    const text = await get().catch(() => null);
    if (text == null) { toast('Couldn’t make the brief. Try again in a moment.', 'error'); return; }
    modal('Your brief', h('div', { class: 'space-y-3' }, h('p', { class: 'meta' }, 'Select it all and copy it into the new account.'), h('textarea', { class: 'input min-h-[50vh] font-mono text-[13px]', readonly: true }, text)), { wide: true });
  }
}

// ---- Help ---------------------------------------------------------------------------------------------

const HELP = [['start', 'Getting started'], ['apps', 'Connecting apps and agents'], ['work', 'Threads, tasks and handoffs'], ['context', 'Notes and standing orders'],
  ['playbooks', 'Playbooks'], ['wake', 'Wake-ups'], ['usage', 'Usage and budgets'], ['modes', 'Work and personal modes'], ['settings', 'Settings, autonomy and predictions'], ['moving', 'Moving your work to a new account'], ['pause', 'Pausing'], ['integrations', 'Connections'], ['phone', 'Ideas from your phone'], ['slack', 'Slack'], ['teams', 'Teams and Outlook'], ['accounts', 'Accounts and hosting'], ['security', 'Security and privacy'], ['faq', 'Troubleshooting']];
const helpCache = new Map();
async function helpText(slug) {
  if (!helpCache.has(slug)) {
    const res = await fetch(`/static/help/${slug}.md`);
    if (!res.ok) throw new ApiError(404, 'No such help page.');
    helpCache.set(slug, await res.text());
  }
  return helpCache.get(slug);
}

async function helpView(main, id) {
  const slug = HELP.some(([s]) => s === id) ? id : 'start';
  const search = h('input', { class: 'input', type: 'search', placeholder: 'Search help', 'aria-label': 'Search help', id: 'help-search' });
  const nav = h('nav', { class: 'space-y-0.5' });
  const article = h('article', { class: 'wiki' });
  const after = h('div', { class: 'max-w-[72ch]' });
  main.replaceChildren(page(h('div', { class: 'grid gap-8 pt-8 md:grid-cols-[220px_1fr] md:pt-10' },
    h('aside', { class: 'space-y-3 md:sticky md:top-8 md:self-start' }, h('div', { class: 'label' }, 'Help'), search, nav), h('div', { class: 'min-w-0' }, article, after))));
  function paintNav(matches) {
    nav.replaceChildren(...HELP.filter(([s]) => !matches || matches.has(s)).map(([s, title]) => h('a', { href: `#/help/${s}`, class: `block rounded-[5px] px-2.5 py-1.5 text-[14.5px] ${s === slug ? 'bg-field font-semibold' : 'text-muted hover:bg-hover hover:text-ink'}` }, title)),
      matches && !matches.size ? h('p', { class: 'px-2.5 text-[14px] text-muted' }, 'Nothing matches.') : '');
  }
  let timer;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = search.value.trim().toLowerCase();
      if (!q) return paintNav(null);
      const texts = await Promise.all(HELP.map(async ([s]) => [s, (await helpText(s)).toLowerCase()]));
      paintNav(new Set(texts.filter(([, t]) => t.includes(q)).map(([s]) => s)));
    }, 150);
  });
  paintNav(null);
  article.innerHTML = wiki(await helpText(slug));
  const i = HELP.findIndex(([s]) => s === slug);
  const next = HELP[i + 1];
  if (next) after.append(h('a', { href: `#/help/${next[0]}`, class: 'mt-10 flex items-center justify-between rounded-[8px] border-[1.5px] border-ink p-4 transition-colors hover:bg-hover' }, h('span', { class: 'meta' }, 'Next'), h('span', { class: 'wide font-bold' }, next[1])));
  main.querySelector('.overflow-y-auto')?.scrollTo(0, 0);
  return null;
}

// ---- boot --------------------------------------------------------------------------------------------

const VIEWS = { needs: needsView, threads: threadsView, tasks: tasksView, playbooks: playbooksView, crew: crewView, agents: crewView, context: contextView, usage: usageView, integrations: integrationsView, connections: integrationsView, settings: settingsView, help: helpView, account: accountView, accounts: accountsView };

async function render() {
  const main = document.getElementById('main');
  if (!main || !S.me) return;
  const r = route();
  paintRail();
  const rail = document.getElementById('rail');
  if (rail && isPhone()) rail.classList.add('hidden');
  paintPhoneBars();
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
  } catch (e) {
    // The mode we remembered is gone or isn't ours (another account signed in here): let the server pick.
    if (e.status === 404 && S.ws) { S.ws = ''; localStorage.removeItem('backbone.mode'); return boot(); }
    if (!(e instanceof ApiError)) return offlinePage();
    showLogin();
    return;
  }
  S.ws = S.me.workspace;
  localStorage.setItem('backbone.mode', S.ws);
  if (route().view === 'connect') return connectPage(route().id || '');
  shell();
  await refreshRail();
  openStream();
  refreshModeCounts();
  await render();
}

// No signal: the app still opens (the service worker kept it), so say so plainly instead of a sign-in form.
function offlinePage() {
  focusPage(h('h1', { class: 'display text-[clamp(34px,5vw,48px)]' }, 'You’re offline'),
    h('div', null, h('p', { class: 'text-[16px] text-muted' }, 'Backbone needs a connection to show live work. Nothing is lost; it picks up where you left off.'),
      h('button', { class: 'btn btn-primary mt-6', onclick: boot }, 'Try again')));
  window.addEventListener('online', boot, { once: true });
}

if ('serviceWorker' in navigator && window.isSecureContext) {
  window.addEventListener('load', () => navigator.serviceWorker.register('/sw.js').catch(() => {}));
}

window.addEventListener('hashchange', () => {
  if (!S.me) return;
  if (route().view === 'connect' || !document.getElementById('main')) boot();
  else render();
});
boot();
