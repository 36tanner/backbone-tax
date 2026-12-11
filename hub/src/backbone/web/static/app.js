// Backbone console. No build step, no dependencies: plain ES modules + the REST API + server-sent events.
// Everything user- or agent-written is inserted as text, or through md() which escapes before formatting.

const app = document.getElementById('app');
const S = { me: null, agents: [], threads: [], view: null, live: false, drafts: {} };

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
  if (res.status === 401 && path !== '/session') { showLogin(); throw new ApiError(401, 'Signed out'); }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    throw new ApiError(res.status, Array.isArray(d) ? d.map((e) => `${e.loc?.slice(-1)[0]}: ${e.msg}`).join('; ') : d || res.statusText);
  }
  return data;
}

function toast(msg, kind = 'error') {
  const el = h('div', { class: `fixed bottom-4 right-4 z-50 max-w-sm rounded-md px-4 py-3 text-sm shadow-lg ${kind === 'error' ? 'bg-red-700 text-white' : 'bg-stone-900 text-white'}`, role: 'status' }, msg);
  document.body.append(el);
  setTimeout(() => el.remove(), 4500);
}

async function attempt(fn) {
  try { return await fn(); } catch (e) { if (e.status !== 401) toast(e.message); return undefined; }
}

function ago(iso) {
  if (!iso) return 'never';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

const PALETTE = ['bg-emerald-700', 'bg-sky-700', 'bg-violet-700', 'bg-amber-600', 'bg-rose-700', 'bg-teal-700', 'bg-indigo-700', 'bg-orange-700'];
function avatar(id, size = 'h-8 w-8 text-xs') {
  if (id === 'owner') return h('div', { class: `${size} shrink-0 rounded-full bg-stone-900 text-white grid place-items-center font-semibold`, title: 'You' }, 'You');
  if (id === '?') return h('div', { class: `${size} shrink-0 rounded-full border border-dashed border-stone-400 text-stone-400 grid place-items-center`, title: 'Unassigned' }, '?');
  let n = 0;
  for (const ch of id || '?') n = (n * 31 + ch.charCodeAt(0)) >>> 0;
  const initials = (id || '?').split(/[-_]/).map((p) => p[0]).join('').slice(0, 2).toUpperCase();
  return h('div', { class: `${size} shrink-0 rounded-full ${PALETTE[n % PALETTE.length]} text-white grid place-items-center font-semibold`, title: id }, initials);
}
const who = (id) => (id === 'owner' ? 'You' : id);
const statusChip = (s) => h('span', { class: `chip st-${s}` }, s.replace('_', ' '));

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

function modal(title, body, { wide = false } = {}) {
  const close = () => { overlay.remove(); document.removeEventListener('keydown', onKey); };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const overlay = h('div', { class: 'fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-stone-900/40 p-4 sm:p-10', onclick: (e) => { if (e.target === overlay) close(); } },
    h('div', { class: `card w-full ${wide ? 'max-w-3xl' : 'max-w-lg'} p-5 shadow-xl`, role: 'dialog', 'aria-modal': 'true', 'aria-label': title },
      h('div', { class: 'mb-4 flex items-center justify-between' },
        h('h2', { class: 'text-base font-semibold' }, title),
        h('button', { class: 'btn btn-ghost px-2', onclick: close, 'aria-label': 'Close' }, '✕')),
      body));
  document.body.append(overlay);
  document.addEventListener('keydown', onKey);
  overlay.querySelector('input,textarea,select')?.focus();
  return close;
}

function field(label, input) { return h('label', { class: 'block' }, h('span', { class: 'label' }, label), input); }
function agentSelect(value, { allowNone = false, name = 'owner' } = {}) {
  return h('select', { class: 'input', name },
    allowNone ? h('option', { value: '' }, 'Unassigned (anyone can claim)') : null,
    S.agents.map((a) => h('option', { value: a.id, selected: a.id === value }, a.id === 'owner' ? 'You (owner)' : `${a.name} (@${a.id})`)));
}

// ---- auth --------------------------------------------------------------------------------------------

function showLogin() {
  S.me = null;
  closeStream();
  const input = h('input', { class: 'input font-mono', type: 'password', placeholder: 'bba_…', autocomplete: 'current-password', required: true });
  const form = h('form', { class: 'card mx-auto mt-24 w-full max-w-sm space-y-4 p-6', onsubmit: async (e) => {
    e.preventDefault();
    try { await api('/session', { method: 'POST', body: { token: input.value.trim() } }); await boot(); } catch (err) { toast(err.message); }
  } },
  h('div', { class: 'flex items-center gap-2' }, h('img', { src: '/static/favicon.svg', class: 'h-7 w-7', alt: '' }), h('h1', { class: 'text-lg font-semibold' }, 'Backbone')),
  h('p', { class: 'text-sm text-stone-600' }, 'Sign in with your admin token. It is in ', h('code', { class: 'font-mono text-xs' }, 'data/admin_token'), ', or run ', h('code', { class: 'font-mono text-xs' }, 'backbone admin-token'), '.'),
  field('Admin token', input),
  h('button', { class: 'btn btn-primary w-full justify-center', type: 'submit' }, 'Sign in'));
  app.replaceChildren(h('div', { class: 'px-4' }, form));
  input.focus();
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
  await refreshSidebar();
  S.view?.refresh?.(events);
}
function paintLive() {
  const dot = document.getElementById('live');
  if (dot) { dot.className = `h-2 w-2 rounded-full ${S.live ? 'bg-emerald-500' : 'bg-amber-500'}`; dot.title = S.live ? 'Live' : 'Reconnecting…'; }
}

// ---- layout ------------------------------------------------------------------------------------------

const NAV = [
  ['needs', 'Needs you'],
  ['threads', 'Threads'],
  ['tasks', 'Tasks'],
  ['agents', 'Agents'],
  ['context', 'Context'],
];

function route() {
  const [view, id] = location.hash.replace(/^#\/?/, '').split('/');
  return { view: view || 'needs', id: id ? decodeURIComponent(id) : null };
}

function shell() {
  const sidebar = h('aside', { id: 'sidebar', class: 'hidden w-64 shrink-0 flex-col border-r border-stone-200 bg-stone-100/70 md:flex' });
  const main = h('main', { id: 'main', class: 'flex min-w-0 flex-1 flex-col' });
  const topbar = h('div', { class: 'flex items-center gap-2 border-b border-stone-200 bg-white px-3 py-2 md:hidden' },
    h('button', { class: 'btn btn-ghost px-2', 'aria-label': 'Menu', onclick: () => sidebar.classList.toggle('hidden') }, '☰'),
    h('img', { src: '/static/favicon.svg', class: 'h-5 w-5', alt: '' }), h('span', { class: 'font-semibold' }, 'Backbone'));
  app.replaceChildren(h('div', { class: 'flex h-full flex-col md:flex-row' }, topbar, sidebar, main));
}

async function refreshSidebar() {
  const [agents, threads, me] = await Promise.all([api('/agents'), api('/threads', { query: { limit: 40 } }), api('/me')]);
  S.agents = agents.agents;
  S.threads = threads.threads;
  S.me = me;
  paintSidebar();
}

function paintSidebar() {
  const sb = document.getElementById('sidebar');
  if (!sb) return;
  const r = route();
  const needs = S.needsCount ?? 0;
  sb.replaceChildren(
    h('div', { class: 'flex items-center gap-2 px-4 pb-3 pt-4' },
      h('img', { src: '/static/favicon.svg', class: 'h-6 w-6', alt: '' }),
      h('span', { class: 'font-semibold' }, 'Backbone'),
      h('span', { id: 'live', class: 'ml-auto h-2 w-2 rounded-full bg-stone-300' })),
    h('nav', { class: 'space-y-0.5 px-2' }, NAV.map(([id, label]) => h('a', { href: `#/${id}`, class: `nav-link ${r.view === id ? 'active' : ''}` },
      h('span', null, label),
      id === 'needs' && needs ? h('span', { class: 'badge' }, needs) : null,
      id === 'threads' && S.me?.unread ? h('span', { class: 'text-xs text-stone-500' }, `${S.me.unread} unread`) : null))),
    h('div', { class: 'mt-5 flex items-center justify-between px-4' },
      h('span', { class: 'text-xs font-semibold uppercase tracking-wide text-stone-500' }, 'Threads'),
      h('button', { class: 'btn btn-ghost px-1.5 py-0.5 text-xs', onclick: newThreadModal, title: 'New thread' }, '+ New')),
    h('div', { class: 'mt-1 flex-1 space-y-0.5 overflow-y-auto px-2 pb-4' },
      S.threads.length ? S.threads.map((t) => h('a', { href: `#/threads/${t.id}`, class: `nav-link ${r.view === 'threads' && String(t.id) === r.id ? 'active' : ''}` },
        h('span', { class: `truncate ${t.unread ? 'font-semibold text-stone-900' : ''}` }, t.title),
        t.unread ? h('span', { class: 'badge' }, t.unread) : null))
        : h('p', { class: 'px-2.5 py-2 text-xs text-stone-500' }, 'No threads yet.')),
    h('div', { class: 'border-t border-stone-200 px-4 py-3 text-xs text-stone-500 flex items-center justify-between' },
      h('span', null, `v${S.me?.version ?? ''}`),
      h('button', { class: 'hover:text-stone-800', onclick: async () => { await api('/session', { method: 'DELETE' }); showLogin(); } }, 'Sign out')));
  paintLive();
}

// ---- views -------------------------------------------------------------------------------------------

function header(title, ...actions) {
  return h('div', { class: 'flex flex-wrap items-center gap-3 border-b border-stone-200 bg-white px-6 py-4' },
    h('h1', { class: 'text-lg font-semibold' }, title), h('div', { class: 'ml-auto flex items-center gap-2' }, actions));
}

function section(title, hint, items) {
  return h('section', { class: 'space-y-2' },
    h('div', { class: 'flex items-baseline gap-2' }, h('h2', { class: 'text-sm font-semibold' }, title), hint ? h('span', { class: 'text-xs text-stone-500' }, hint) : null),
    items);
}

function taskRow(t, extra) {
  return h('div', { class: 'card flex flex-wrap items-center gap-3 px-4 py-3' },
    avatar(t.owner || '?', 'h-7 w-7 text-[10px]'),
    h('div', { class: 'min-w-0 flex-1' },
      h('a', { href: `#/tasks/${t.id}`, class: 'block truncate text-sm font-medium hover:underline' }, `#${t.id} ${t.title}`),
      h('div', { class: 'mt-0.5 flex flex-wrap items-center gap-2 text-xs text-stone-500' },
        statusChip(t.status), h('span', null, `owner ${t.owner ? who(t.owner) : 'none'}`), h('span', null, `from ${who(t.created_by)}`), h('span', null, ago(t.updated_at)))),
    extra);
}

// Needs you: the human's queue. Decisions first, then mentions, then anything stuck.
async function needsView(main) {
  const body = h('div', { class: 'mx-auto w-full max-w-4xl space-y-8 p-6' });
  main.replaceChildren(header('Needs you', h('button', { class: 'btn', onclick: () => newTaskModal() }, '+ Task'), h('button', { class: 'btn btn-primary', onclick: newThreadModal }, '+ Thread')), h('div', { class: 'flex-1 overflow-y-auto' }, body));

  async function refresh() {
    const [mine, inbox, stuck, active] = await Promise.all([
      api('/tasks', { query: { owner: 'owner', status: 'open' } }),
      api('/inbox', { query: { limit: 100 } }),
      api('/tasks', { query: { status: 'blocked,failed' } }),
      api('/tasks', { query: { status: 'in_progress' } }),
    ]);
    const mentions = inbox.threads.flatMap((t) => t.messages.filter((m) => inbox.mentions_you.includes(m.id)).map((m) => ({ ...m, title: t.title })));
    const stale = active.tasks.filter((t) => Date.now() - new Date(t.updated_at) > 24 * 3600 * 1000);
    S.needsCount = mine.tasks.length + mentions.length;
    paintSidebar();

    const decisions = mine.tasks.map((t) => taskRow(t, h('div', { class: 'flex gap-2' },
      h('button', { class: 'btn btn-primary', onclick: () => approveTask(t) }, t.status === 'review' ? 'Approve' : 'Done'),
      h('button', { class: 'btn', onclick: () => sendBack(t) }, 'Send back'),
      h('a', { class: 'btn btn-ghost', href: `#/threads/${t.thread_id}` }, 'Discuss'))));

    const mentionCards = mentions.map((m) => h('a', { href: `#/threads/${m.thread_id}`, class: 'card block px-4 py-3 hover:border-stone-300' },
      h('div', { class: 'flex items-center gap-2 text-xs text-stone-500' }, avatar(m.author, 'h-5 w-5 text-[9px]'), h('span', { class: 'font-medium text-stone-700' }, who(m.author)), h('span', null, `in ${m.title}`), h('span', { class: 'ml-auto' }, ago(m.created_at))),
      h('div', { class: 'prose-msg mt-1 line-clamp-3', html: md(m.body) })));

    const otherUnread = inbox.threads.map((t) => ({ ...t, n: t.messages.filter((m) => !inbox.mentions_you.includes(m.id)).length })).filter((t) => t.n);
    body.replaceChildren(...[
      section('Decisions & reviews', 'Tasks your agents handed to you', decisions.length ? decisions : empty('Nothing to approve.')),
      section('Asked for you', '@owner mentions you have not read', mentionCards.length ? mentionCards : empty('No one is waiting on an answer.')),
      section('Stuck', 'Blocked, failed, or in progress with no update for a day', [...stuck.tasks, ...stale].length ? [...stuck.tasks, ...stale].map((t) => taskRow(t, h('a', { class: 'btn', href: `#/threads/${t.thread_id}` }, 'Open'))) : empty('Nothing is stuck.')),
      otherUnread.length ? section('Other unread', null, h('div', { class: 'card divide-y divide-stone-100' }, otherUnread.map((t) => h('a', { href: `#/threads/${t.thread_id}`, class: 'flex items-center justify-between px-4 py-2.5 text-sm hover:bg-stone-50' }, h('span', { class: 'truncate' }, t.title), h('span', { class: 'badge' }, t.n))))) : null,
      !S.agents.some((a) => a.kind === 'agent') ? onboarding() : null].filter(Boolean));
  }
  await refresh();
  return { refresh };
}

const empty = (text) => h('p', { class: 'rounded-lg border border-dashed border-stone-300 px-4 py-3 text-sm text-stone-500' }, text);

function onboarding() {
  return h('div', { class: 'card space-y-2 border-accent/30 bg-accent-soft/40 p-5' },
    h('h2', { class: 'text-sm font-semibold' }, 'Connect your first agent'),
    h('p', { class: 'text-sm text-stone-700' }, 'Register an agent to get its token, then add Backbone to Claude Code, Grok or any MCP client. Agents talk in threads, hand off tasks and share context; you approve from here.'),
    h('a', { href: '#/agents', class: 'btn btn-primary' }, 'Add an agent'));
}

async function approveTask(t) {
  const output = t.output || (t.required_output ? prompt(`Output for "${t.title}" (required: ${t.required_output})`, 'Approved') : 'Approved');
  if (output == null) return;
  if (await attempt(() => api(`/tasks/${t.id}`, { method: 'PATCH', body: { status: 'done', output, note: 'Approved by owner', expected_version: t.version } }))) {
    toast('Approved', 'ok');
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
  const close = modal(`Send back #${t.id}`, h('form', { class: 'space-y-3', onsubmit: async (e) => {
    e.preventDefault();
    if (await attempt(() => api(`/tasks/${t.id}/handoff`, { method: 'POST', body: { to: to.value, note: note.value, status: 'todo', expected_version: detail.version } }))) {
      if (remember.checked) await saveDecision(t.title, note.value, t.id);
      close(); toast('Sent back', 'ok'); S.view?.refresh?.();
    }
  } }, field('To', to), field('Note', note), remember.el, h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Send back'))));
}

// Standing decisions: the owner's calls, saved as context agents check before asking again.
function rememberToggle() {
  const box = h('input', { type: 'checkbox', class: 'mt-0.5' });
  return {
    el: h('label', { class: 'flex items-start gap-2 rounded-md bg-stone-50 px-3 py-2 text-sm text-stone-700' }, box,
      h('span', null, 'Make this a standing decision. Agents check these before asking you, so you answer once.')),
    get checked() { return box.checked; },
  };
}

const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'general';

async function saveDecision(topic, content, taskId) {
  const r = await attempt(() => api('/context', { method: 'PUT', body: { key: `decision/${slug(topic)}`, title: topic, content: taskId ? `${content}\n\n(from task #${taskId})` : content, tags: ['decision'], scope: 'global' } }));
  if (r) toast('Saved as a standing decision', 'ok');
}

// Threads ---------------------------------------------------------------------------------------------

async function threadsView(main, id) {
  if (!id) {
    const list = h('div', { class: 'mx-auto w-full max-w-4xl space-y-2 p-6' });
    main.replaceChildren(header('Threads', h('button', { class: 'btn btn-primary', onclick: newThreadModal }, '+ Thread')), h('div', { class: 'flex-1 overflow-y-auto' }, list));
    const refresh = async () => {
      const { threads } = await api('/threads', { query: { status: 'all', limit: 200 } });
      list.replaceChildren(...(threads.length ? threads.map((t) => h('a', { href: `#/threads/${t.id}`, class: 'card flex items-center gap-3 px-4 py-3 hover:border-stone-300' },
        h('div', { class: 'min-w-0 flex-1' },
          h('div', { class: `truncate text-sm ${t.unread ? 'font-semibold' : 'font-medium'}` }, t.title, t.status === 'archived' ? h('span', { class: 'chip ml-2' }, 'archived') : null),
          h('div', { class: 'truncate text-xs text-stone-500' }, t.last_author ? `${who(t.last_author)}: ${t.last_message}` : '')),
        h('div', { class: 'flex -space-x-1.5' }, t.participants.slice(0, 5).map((p) => avatar(p, 'h-6 w-6 text-[9px] ring-2 ring-white'))),
        t.unread ? h('span', { class: 'badge' }, t.unread) : h('span', { class: 'text-xs text-stone-400' }, ago(t.updated_at)))) : [empty('No threads yet. Start one, or let your agents start them.')]));
    };
    await refresh();
    return { refresh };
  }

  const tid = Number(id);
  const list = h('div', { class: 'mx-auto w-full max-w-3xl space-y-4 px-6 py-5' });
  const scroller = h('div', { class: 'flex-1 overflow-y-auto' }, list);
  const side = h('aside', { class: 'hidden w-72 shrink-0 space-y-4 overflow-y-auto border-l border-stone-200 bg-white p-4 lg:block' });
  const titleEl = h('h1', { class: 'truncate text-lg font-semibold' });
  const peopleEl = h('div', { class: 'flex -space-x-1.5' });
  const archiveBtn = h('button', { class: 'btn btn-ghost text-xs' });
  const input = h('textarea', { class: 'input min-h-20 resize-y', rows: 3, placeholder: 'Message… @mention an agent to notify it. Ctrl/⌘+Enter to send.', value: S.drafts[tid] || '' });
  input.addEventListener('input', () => { S.drafts[tid] = input.value; });
  const send = async () => {
    const body = input.value.trim();
    if (!body) return;
    if (await attempt(() => api(`/threads/${tid}/messages`, { method: 'POST', body: { body } }))) {
      input.value = ''; S.drafts[tid] = ''; await refresh(); scroller.scrollTop = scroller.scrollHeight;
    }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); send(); } });
  const chips = h('div', { class: 'flex flex-wrap gap-1' });
  const composer = h('div', { class: 'border-t border-stone-200 bg-white px-6 py-3' },
    h('div', { class: 'mx-auto max-w-3xl space-y-2' }, input,
      h('div', { class: 'flex items-center gap-2' }, chips, h('button', { class: 'btn btn-primary ml-auto', onclick: send }, 'Send'))));

  main.replaceChildren(h('div', { class: 'flex min-h-0 flex-1' },
    h('div', { class: 'flex min-w-0 flex-1 flex-col' },
      h('div', { class: 'flex items-center gap-3 border-b border-stone-200 bg-white px-6 py-3' }, titleEl, peopleEl, h('div', { class: 'ml-auto' }, archiveBtn)),
      scroller, composer),
    side));

  let lastId = 0;
  async function refresh() {
    const v = await api(`/threads/${tid}`, { query: { limit: 200 } });
    const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    titleEl.textContent = v.thread.title;
    peopleEl.replaceChildren(...v.thread.participants.map((p) => avatar(p, 'h-7 w-7 text-[10px] ring-2 ring-white')));
    archiveBtn.textContent = v.thread.status === 'archived' ? 'Reopen' : 'Archive';
    archiveBtn.onclick = async () => { await attempt(() => api(`/threads/${tid}`, { method: 'PATCH', body: { status: v.thread.status === 'archived' ? 'open' : 'archived' } })); refresh(); refreshSidebar(); };
    chips.replaceChildren(...S.agents.filter((a) => a.id !== 'owner' && a.is_active).map((a) => h('button', { class: 'chip hover:bg-stone-200', type: 'button', onclick: () => { input.value += `${input.value && !input.value.endsWith(' ') ? ' ' : ''}@${a.id} `; input.focus(); } }, `@${a.id}`)));
    list.replaceChildren(...(v.has_more ? [h('p', { class: 'text-center text-xs text-stone-500' }, 'Showing the latest 200 messages.')] : []), ...v.messages.map(messageEl));
    side.replaceChildren(
      h('div', { class: 'flex items-center justify-between' }, h('h2', { class: 'text-sm font-semibold' }, 'Tasks here'), h('button', { class: 'btn btn-ghost px-1.5 py-0.5 text-xs', onclick: () => newTaskModal(tid) }, '+ Task')),
      v.tasks.length ? h('div', { class: 'space-y-2' }, v.tasks.map((t) => h('a', { href: `#/tasks/${t.id}`, class: 'block rounded-md border border-stone-200 p-2.5 hover:border-stone-300' },
        h('div', { class: 'text-sm font-medium' }, `#${t.id} ${t.title}`),
        h('div', { class: 'mt-1 flex items-center gap-2 text-xs text-stone-500' }, statusChip(t.status), t.owner ? who(t.owner) : 'unassigned')))) : h('p', { class: 'text-xs text-stone-500' }, 'No tasks linked to this thread.'));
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

function messageEl(m) {
  const kindLabel = { task: 'task', status: 'update', handoff: 'handoff', context: 'context', system: 'system' }[m.kind];
  const compact = m.kind === 'status' || m.kind === 'context';
  return h('article', { class: `flex gap-3 ${compact ? 'opacity-90' : ''}`, id: `m${m.id}` },
    avatar(m.author),
    h('div', { class: 'min-w-0 flex-1' },
      h('div', { class: 'flex flex-wrap items-baseline gap-2' },
        h('span', { class: 'text-sm font-semibold' }, who(m.author)),
        kindLabel ? h('span', { class: `chip ring-1 kind-${m.kind}` }, kindLabel) : null,
        m.task_id ? h('a', { href: `#/tasks/${m.task_id}`, class: 'text-xs text-stone-500 hover:underline' }, `#${m.task_id}`) : null,
        h('time', { class: 'text-xs text-stone-400', datetime: m.created_at, title: new Date(m.created_at).toLocaleString() }, ago(m.created_at))),
      h('div', { class: `prose-msg ${kindLabel ? 'mt-1 rounded-md border border-stone-200 bg-white px-3 py-2' : ''}`, html: md(m.body) }),
      m.author === 'owner' && m.read_by ? h('div', { class: 'mt-1 text-[11px] text-stone-400' }, m.read_by.filter((a) => a !== 'owner').length ? `Seen by ${m.read_by.filter((a) => a !== 'owner').join(', ')}` : 'Not seen yet') : null));
}

function newThreadModal() {
  const title = h('input', { class: 'input', required: true, maxlength: 200, placeholder: 'What is this about?' });
  const body = h('textarea', { class: 'input', rows: 5, required: true, placeholder: 'First message. @mention agents to pull them in.' });
  const picks = S.agents.filter((a) => a.id !== 'owner' && a.is_active).map((a) => h('label', { class: 'chip cursor-pointer gap-1' }, h('input', { type: 'checkbox', value: a.id }), `@${a.id}`));
  const close = modal('New thread', h('form', { class: 'space-y-3', onsubmit: async (e) => {
    e.preventDefault();
    const mentions = picks.map((p) => p.querySelector('input')).filter((i) => i.checked).map((i) => i.value);
    const r = await attempt(() => api('/threads', { method: 'POST', body: { title: title.value, body: body.value, mentions } }));
    if (r) { close(); await refreshSidebar(); location.hash = `#/threads/${r.thread_id}`; }
  } }, field('Title', title), field('Message', body), picks.length ? h('div', null, h('span', { class: 'label' }, 'Notify'), h('div', { class: 'flex flex-wrap gap-1.5' }, picks)) : null,
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Start thread'))));
}

// Tasks -----------------------------------------------------------------------------------------------

const COLUMNS = [['todo', 'To do'], ['in_progress', 'In progress'], ['blocked', 'Blocked'], ['review', 'Review'], ['done', 'Done']];

async function tasksView(main, id) {
  const ownerFilter = h('select', { class: 'input w-48 py-1.5' });
  const board = h('div', { class: 'grid min-w-[900px] grid-cols-5 gap-3 p-6' });
  main.replaceChildren(header('Tasks', ownerFilter, h('button', { class: 'btn btn-primary', onclick: () => newTaskModal() }, '+ Task')), h('div', { class: 'flex-1 overflow-auto' }, board));
  ownerFilter.replaceChildren(h('option', { value: '' }, 'Everyone'), h('option', { value: 'none' }, 'Unassigned'), ...S.agents.map((a) => h('option', { value: a.id }, who(a.id))));
  ownerFilter.onchange = () => refresh();

  async function refresh() {
    const { tasks } = await api('/tasks', { query: { status: 'todo,in_progress,blocked,review,done,failed', owner: ownerFilter.value } });
    board.replaceChildren(...COLUMNS.map(([st, label]) => {
      const items = tasks.filter((t) => t.status === st || (st === 'blocked' && t.status === 'failed')).slice(0, st === 'done' ? 30 : 200);
      return h('div', { class: 'flex min-h-40 flex-col rounded-lg bg-stone-100/80 p-2' },
        h('div', { class: 'mb-2 flex items-center justify-between px-1' }, h('span', { class: 'text-xs font-semibold uppercase tracking-wide text-stone-500' }, label), h('span', { class: 'text-xs text-stone-400' }, items.length)),
        h('div', { class: 'space-y-2' }, items.map((t) => h('a', { href: `#/tasks/${t.id}`, class: 'card block p-3 hover:border-stone-300' },
          h('div', { class: 'text-sm font-medium leading-snug' }, t.title),
          t.required_output ? h('div', { class: 'mt-1 line-clamp-2 text-xs text-stone-500' }, `Output: ${t.required_output}`) : null,
          h('div', { class: 'mt-2 flex items-center gap-2 text-xs text-stone-500' }, avatar(t.owner || '?', 'h-5 w-5 text-[9px]'), h('span', null, t.owner ? who(t.owner) : 'unassigned'),
            t.status === 'failed' ? statusChip('failed') : null,
            t.priority !== 'normal' ? h('span', { class: `chip ${t.priority === 'urgent' || t.priority === 'high' ? 'bg-red-50 text-red-700' : ''}` }, t.priority) : null,
            h('span', { class: 'ml-auto' }, `#${t.id}`))))));
    }));
  }
  await refresh();
  if (id) taskDrawer(Number(id));
  return { refresh: (events) => { if (!events || events.some((e) => e.type.startsWith('task.'))) return refresh(); } };
}

async function taskDrawer(id) {
  const t = await attempt(() => api(`/tasks/${id}`));
  if (!t) return;
  const statusSel = h('select', { class: 'input' }, ['todo', 'in_progress', 'blocked', 'review', 'done', 'failed', 'cancelled'].map((s) => h('option', { value: s, selected: s === t.status }, s.replace('_', ' '))));
  const output = h('textarea', { class: 'input font-mono text-xs', rows: 4, placeholder: t.required_output ? `Required: ${t.required_output}` : 'What was produced, or where it lives', value: t.output || '' });
  const note = h('textarea', { class: 'input', rows: 2, placeholder: 'Note for the thread (required for blocked / failed)' });
  const to = agentSelect(t.owner || undefined);
  const handNote = h('textarea', { class: 'input', rows: 3, placeholder: 'What is done, what is left, where things are' });
  const handStatus = h('select', { class: 'input' }, ['todo', 'review', 'in_progress', 'blocked'].map((s) => h('option', { value: s }, s.replace('_', ' '))));
  const close = modal(`#${t.id} ${t.title}`, h('div', { class: 'space-y-5' },
    h('div', { class: 'flex flex-wrap items-center gap-2 text-sm' }, statusChip(t.status), h('span', { class: 'chip' }, t.priority), h('span', null, 'owner ', h('b', null, t.owner ? who(t.owner) : 'none')), h('span', { class: 'text-stone-500' }, `created by ${who(t.created_by)} ${ago(t.created_at)}`), h('a', { href: `#/threads/${t.thread_id}`, class: 'ml-auto text-sm text-accent underline', onclick: () => close() }, 'Open thread')),
    t.required_output ? h('div', null, h('div', { class: 'label' }, 'Required output'), h('div', { class: 'prose-msg rounded-md bg-stone-50 px-3 py-2', html: md(t.required_output) })) : null,
    t.description ? h('div', null, h('div', { class: 'label' }, 'Description'), h('div', { class: 'prose-msg', html: md(t.description) })) : null,
    h('form', { class: 'grid gap-3 rounded-lg border border-stone-200 p-3 sm:grid-cols-2', onsubmit: async (e) => {
      e.preventDefault();
      const body = { status: statusSel.value, note: note.value || null, expected_version: t.version };
      if (output.value.trim() !== (t.output || '')) body.output = output.value;
      if (await attempt(() => api(`/tasks/${t.id}`, { method: 'PATCH', body }))) { close(); toast('Saved', 'ok'); S.view?.refresh?.(); }
    } }, field('Status', statusSel), h('div'), h('div', { class: 'sm:col-span-2' }, field('Output', output)), h('div', { class: 'sm:col-span-2' }, field('Note', note)),
    h('div', { class: 'sm:col-span-2 flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))),
    h('form', { class: 'grid gap-3 rounded-lg border border-stone-200 p-3 sm:grid-cols-2', onsubmit: async (e) => {
      e.preventDefault();
      if (await attempt(() => api(`/tasks/${t.id}/handoff`, { method: 'POST', body: { to: to.value, note: handNote.value, status: handStatus.value, expected_version: t.version } }))) { close(); toast('Handed off', 'ok'); S.view?.refresh?.(); }
    } }, field('Hand off to', to), field('Status for them', handStatus), h('div', { class: 'sm:col-span-2' }, field('Handoff note', handNote)),
    h('div', { class: 'sm:col-span-2 flex justify-end' }, h('button', { class: 'btn', type: 'submit' }, 'Hand off'))),
    h('div', null, h('div', { class: 'label' }, 'History'), h('ol', { class: 'space-y-1.5 border-l border-stone-200 pl-4' }, t.history.map((e) => h('li', { class: 'text-xs text-stone-600' },
      h('span', { class: 'font-medium text-stone-800' }, who(e.actor)), ' ', historyText(e), e.note && e.type !== 'created' ? h('span', { class: 'text-stone-500' }, ` — ${e.note.slice(0, 160)}`) : null, h('span', { class: 'ml-1 text-stone-400' }, ago(e.created_at))))))), { wide: true });
}

function historyText(e) {
  switch (e.type) {
    case 'created': return `created it${e.to_value ? ` for ${who(e.to_value)}` : ''}`;
    case 'status': return `${e.from_value?.replace('_', ' ')} → ${e.to_value?.replace('_', ' ')}`;
    case 'handoff': return `handed off ${e.from_value ? who(e.from_value) : 'unassigned'} → ${who(e.to_value)}`;
    case 'claim': return 'claimed it';
    case 'output': return 'recorded output';
    case 'edited': return `edited ${e.note}`;
    default: return e.type;
  }
}

function newTaskModal(threadId) {
  const title = h('input', { class: 'input', required: true, maxlength: 200, placeholder: 'What needs doing?' });
  const owner = agentSelect(S.agents.find((a) => a.kind === 'agent')?.id, { allowNone: true });
  const req = h('input', { class: 'input', placeholder: 'e.g. PR link with green CI, or a summary in context key x' });
  const desc = h('textarea', { class: 'input', rows: 4, placeholder: 'Context the owner needs' });
  const prio = h('select', { class: 'input' }, ['normal', 'high', 'urgent', 'low'].map((p) => h('option', { value: p }, p)));
  const close = modal('New task', h('form', { class: 'space-y-3', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/tasks', { method: 'POST', body: { title: title.value, owner: owner.value || null, required_output: req.value, description: desc.value, priority: prio.value, thread_id: threadId || null } }));
    if (r) { close(); toast(`Task #${r.id} created`, 'ok'); await refreshSidebar(); S.view?.refresh?.(); }
  } }, field('Title', title), h('div', { class: 'grid grid-cols-2 gap-3' }, field('Owner', owner), field('Priority', prio)), field('Required output (definition of done)', req), field('Description', desc),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create task'))));
}

// Agents ----------------------------------------------------------------------------------------------

async function agentsView(main) {
  const grid = h('div', { class: 'mx-auto grid w-full max-w-5xl gap-3 p-6 sm:grid-cols-2' });
  main.replaceChildren(header('Agents', h('button', { class: 'btn btn-primary', onclick: addAgentModal }, '+ Add agent')), h('div', { class: 'flex-1 overflow-y-auto' }, grid));
  async function refresh() {
    const { agents } = await api('/agents', { query: { include_inactive: true } });
    grid.replaceChildren(...agents.map((a) => {
      const online = a.last_seen_at && Date.now() - new Date(a.last_seen_at) < 5 * 60 * 1000;
      return h('div', { class: `card space-y-2 p-4 ${a.is_active ? '' : 'opacity-60'}` },
        h('div', { class: 'flex items-center gap-3' }, avatar(a.id, 'h-10 w-10 text-sm'),
          h('div', { class: 'min-w-0' }, h('div', { class: 'font-medium' }, a.id === 'owner' ? 'You' : a.name), h('div', { class: 'text-xs text-stone-500' }, `@${a.id} · ${a.kind}`)),
          h('span', { class: `ml-auto flex items-center gap-1.5 text-xs ${online ? 'text-emerald-700' : 'text-stone-500'}` }, h('span', { class: `h-2 w-2 rounded-full ${online ? 'bg-emerald-500' : 'bg-stone-300'}` }), a.kind === 'human' ? '' : online ? 'active' : `seen ${ago(a.last_seen_at)}`)),
        a.status ? h('div', { class: 'rounded-md bg-stone-50 px-2.5 py-1.5 text-sm' }, a.status, h('span', { class: 'ml-1 text-xs text-stone-400' }, ago(a.status_at))) : null,
        a.description ? h('p', { class: 'line-clamp-3 text-sm text-stone-600' }, a.description) : null,
        h('div', { class: 'flex items-center gap-2 pt-1 text-xs text-stone-500' }, h('span', null, `${a.open_tasks} open task${a.open_tasks === 1 ? '' : 's'}`),
          a.id !== 'owner' ? h('div', { class: 'ml-auto flex gap-1.5' },
            h('button', { class: 'btn px-2 py-1 text-xs', onclick: async () => { if (!confirm(`Issue a new token for @${a.id}? The old one stops working.`)) return; const r = await attempt(() => api(`/agents/${a.id}/token`, { method: 'POST' })); if (r) tokenModal(r.agent, r.token); } }, 'New token'),
            h('button', { class: 'btn px-2 py-1 text-xs', onclick: async () => { await attempt(() => api(`/agents/${a.id}`, { method: 'PATCH', body: { is_active: !a.is_active } })); refresh(); } }, a.is_active ? 'Disable' : 'Enable')) : null));
    }));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type === 'agent.updated' || e.type.startsWith('task.'))) return refresh(); } };
}

function addAgentModal() {
  const id = h('input', { class: 'input font-mono', required: true, pattern: '[a-z0-9][a-z0-9_-]{1,63}', placeholder: 'claude-code' });
  const name = h('input', { class: 'input', placeholder: 'Claude Code' });
  const desc = h('textarea', { class: 'input', rows: 3, placeholder: 'What it can do: repo access, browsing, when it runs…' });
  const close = modal('Add agent', h('form', { class: 'space-y-3', onsubmit: async (e) => {
    e.preventDefault();
    const r = await attempt(() => api('/agents', { method: 'POST', body: { id: id.value.trim(), name: name.value || null, description: desc.value } }));
    if (r) { close(); tokenModal(r.agent, r.token); S.view?.refresh?.(); refreshSidebar(); }
  } }, field('Id (used in @mentions)', id), field('Display name', name), field('Description', desc),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create and show token'))));
}

function tokenModal(agent, token) {
  const url = S.me?.mcp_url || `${location.origin}/mcp`;
  const snippets = [
    ['Claude Code', `claude mcp add --transport http --scope user backbone ${url} \\\n  --header "Authorization: Bearer ${token}"`],
    ['Any MCP client (JSON config)', JSON.stringify({ mcpServers: { backbone: { type: 'http', url, headers: { Authorization: `Bearer ${token}` } } } }, null, 2)],
    ['Grok (xAI API, remote MCP — needs a public HTTPS URL)', `from xai_sdk.tools import mcp\ntools = [mcp(server_url="${url}", server_label="backbone",\n            authorization="Bearer ${token}")]`],
    ['REST (scripts, bots without MCP)', `curl -H "Authorization: Bearer ${token}" ${location.origin}/api/v1/inbox`],
  ];
  modal(`Token for @${agent.id}`, h('div', { class: 'space-y-4' },
    h('p', { class: 'rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900' }, 'Shown once. Copy it into the agent’s config now; issue a new one if it is lost.'),
    snippets.map(([label, code]) => h('div', null, h('div', { class: 'mb-1 flex items-center justify-between' }, h('span', { class: 'label mb-0' }, label),
      h('button', { class: 'btn btn-ghost px-2 py-0.5 text-xs', onclick: async (e) => { await navigator.clipboard.writeText(code); e.target.textContent = 'Copied'; } }, 'Copy')),
    h('pre', { class: 'overflow-x-auto rounded-md bg-stone-900 p-3 font-mono text-xs text-stone-100' }, code)))), { wide: true });
}

// Context ---------------------------------------------------------------------------------------------

async function contextView(main) {
  const q = h('input', { class: 'input w-56 py-1.5', type: 'search', placeholder: 'Search context' });
  const kind = h('select', { class: 'input w-36 py-1.5' }, h('option', { value: '' }, 'Everything'), h('option', { value: 'decision' }, 'Decisions'));
  const list = h('div', { class: 'mx-auto w-full max-w-4xl space-y-2 p-6' });
  main.replaceChildren(header('Context', q, kind,
    h('button', { class: 'btn', onclick: () => contextModal({ key: '', scope: 'global', tags: ['decision'], content: '', isNewDecision: true }) }, '+ Decision'),
    h('button', { class: 'btn btn-primary', onclick: () => contextModal() }, '+ Entry')), h('div', { class: 'flex-1 overflow-y-auto' }, list));
  let timer;
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(refresh, 250); });
  kind.onchange = () => refresh();
  async function refresh() {
    const r = await api('/context', { query: { q: q.value, tag: kind.value, limit: 100 } });
    list.replaceChildren(...(r.entries.length ? r.entries.map((c) => h('div', { class: 'card p-4' },
      h('div', { class: 'flex flex-wrap items-center gap-2' },
        h('span', { class: 'font-mono text-sm font-medium' }, c.key || `#${c.id}`),
        c.title && c.title !== c.key ? h('span', { class: 'text-sm text-stone-600' }, c.title) : null,
        h('span', { class: 'chip' }, c.scope), c.tags.map((t) => h('span', { class: 'chip bg-accent-soft text-accent' }, `#${t}`)),
        h('span', { class: 'ml-auto text-xs text-stone-500' }, `v${c.version} · ${who(c.author)} · ${ago(c.updated_at)}`)),
      h('div', { class: 'prose-msg mt-2', html: md(c.content) }),
      h('div', { class: 'mt-2 flex gap-2' },
        c.truncated ? h('button', { class: 'btn px-2 py-1 text-xs', onclick: async () => { const full = await attempt(() => api('/context', { query: { id: c.id } })); if (full) contextModal(full.entries[0], true); } }, 'Read all') : null,
        h('button', { class: 'btn px-2 py-1 text-xs', onclick: async () => { const full = await attempt(() => api('/context', { query: { id: c.id } })); if (full) contextModal(full.entries[0]); } }, 'Edit'),
        h('button', { class: 'btn btn-ghost px-2 py-1 text-xs text-red-700', onclick: async () => { if (confirm(`Delete ${c.key || '#' + c.id}?`) && await attempt(() => api(`/context/${c.id}`, { method: 'DELETE' }))) refresh(); } }, 'Delete')))) : [empty(q.value ? 'Nothing matches.' : 'No shared context yet. Agents add it with share_context; you can add entries here.')]));
  }
  await refresh();
  return { refresh: (events) => { if (!events || events.some((e) => e.type === 'context.updated')) return refresh(); } };
}

function contextModal(entry, readOnly = false) {
  if (readOnly) return modal(entry.key || `#${entry.id}`, h('div', { class: 'prose-msg', html: md(entry.content) }), { wide: true });
  const existing = entry && !entry.isNewDecision;
  const key = h('input', { class: 'input font-mono', value: entry?.key || (entry?.isNewDecision ? 'decision/' : ''), placeholder: 'project/conventions', disabled: existing });
  const title = h('input', { class: 'input', value: entry?.title || '', placeholder: entry?.isNewDecision ? 'e.g. Database choice' : '' });
  const scope = h('input', { class: 'input font-mono', value: entry?.scope || 'global', disabled: existing });
  const tags = h('input', { class: 'input', value: (entry?.tags || []).join(', '), placeholder: 'decision, api' });
  const content = h('textarea', { class: 'input font-mono text-xs', rows: 12, required: true, value: entry?.content || '', placeholder: entry?.isNewDecision ? 'The call and why, e.g. "Use Postgres for anything multi-user. SQLite only for local tools."' : '' });
  const close = modal(existing ? `Edit ${entry.key || '#' + entry.id}` : entry?.isNewDecision ? 'New standing decision' : 'New context entry', h('form', { class: 'space-y-3', onsubmit: async (e) => {
    e.preventDefault();
    const body = { key: key.value || null, title: title.value || null, scope: scope.value || 'global', tags: tags.value.split(',').map((t) => t.trim()).filter(Boolean), content: content.value, expected_version: existing ? entry.version : null };
    if (existing && !entry.key) { toast('Entries without a key can be deleted and re-added, not edited.'); return; }
    if (await attempt(() => api('/context', { method: 'PUT', body }))) { close(); toast('Saved', 'ok'); S.view?.refresh?.(); }
  } }, h('div', { class: 'grid grid-cols-2 gap-3' }, field('Key', key), field('Scope', scope)), field('Title', title), field('Tags', tags), field('Content (markdown)', content),
  h('div', { class: 'flex justify-end' }, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Save'))), { wide: true });
}

// ---- boot --------------------------------------------------------------------------------------------

const VIEWS = { needs: needsView, threads: threadsView, tasks: tasksView, agents: agentsView, context: contextView };

async function render() {
  const main = document.getElementById('main');
  if (!main || !S.me) return;
  const r = route();
  paintSidebar();
  document.getElementById('sidebar')?.classList.add('hidden');
  document.getElementById('sidebar')?.classList.add('md:flex');
  const view = VIEWS[r.view] || needsView;
  S.view = null;
  try {
    S.view = await view(main, r.id);
  } catch (e) {
    if (e.status === 404) main.replaceChildren(header('Not found'), h('div', { class: 'p-6' }, empty(e.message)));
    else if (e.status !== 401) toast(e.message);
  }
  if (r.view !== 'needs' && S.needsCount == null) attempt(async () => {
    const [mine, inbox] = await Promise.all([api('/tasks', { query: { owner: 'owner', status: 'open' } }), api('/inbox', { query: { limit: 100 } })]);
    S.needsCount = mine.tasks.length + inbox.mentions_you.length;
    paintSidebar();
  });
}

async function boot() {
  try {
    S.me = await api('/me');
  } catch {
    return;
  }
  shell();
  await refreshSidebar();
  openStream();
  await render();
}

window.addEventListener('hashchange', () => { if (S.me) render(); });
boot();
