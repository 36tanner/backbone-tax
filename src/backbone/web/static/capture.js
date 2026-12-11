// Send an idea from your phone. This page holds phone keys only: each can post into one mode's Ideas
// thread and read nothing back, so a lost or borrowed phone gives away no work.
// Keys arrive in the link's fragment (#k=<id>.<secret>&n=<mode>&a=<agents>), which never reaches a server,
// and are kept in this browser's storage. Ideas that can't be sent (no signal) wait here and go later.
import { flag } from '/static/flags.js';

const KEYS = 'backbone.capture.keys';
const QUEUE = 'backbone.capture.queue';
const LAST = 'backbone.capture.last';

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value') el.value = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat(Infinity)) if (c != null && c !== false) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}

const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } };
const save = (k, v) => localStorage.setItem(k, JSON.stringify(v));
let announce = () => {};  // shows a note without redrawing (which would wipe a half-typed idea)
const uid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);

// A phone link: take the key out of the address bar at once, so it isn't left in history or screenshots.
function takeKeyFromLink() {
  const params = new URLSearchParams(location.hash.slice(1));
  const k = params.get('k');
  if (!k) return null;
  const [id, secret] = k.split('.');
  history.replaceState(null, '', location.pathname + location.search);
  if (!id || !secret?.startsWith('bbh_')) return null;
  const keys = load(KEYS, []).filter((x) => x.id !== id);
  const key = { id, secret, mode: (params.get('n') || 'Work').slice(0, 40), agents: (params.get('a') || '').split(',').filter(Boolean).slice(0, 12) };
  keys.push(key);
  save(KEYS, keys);
  save(LAST, id);
  return key;
}

async function send(item) {
  const key = load(KEYS, []).find((k) => k.id === item.key);
  if (!key) return { ok: false, final: true, why: 'This phone no longer has that key.' };
  try {
    const r = await fetch(`/hooks/${encodeURIComponent(key.id)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${key.secret}` },
      body: JSON.stringify({ id: item.id, text: item.text, title: item.title || undefined, for: item.for?.length ? item.for : undefined, url: item.url || undefined }),
    });
    if (r.ok) {
      const body = await r.json().catch(() => ({}));
      return body.posted === false ? { ok: false, final: true, why: body.why === 'paused by the owner' ? 'That mode is paused.' : `Not posted: ${body.why}.` } : { ok: true };
    }
    const detail = (await r.json().catch(() => ({}))).detail;
    const why = typeof detail === 'string' ? detail : r.status === 401 ? 'This key was replaced or removed. Get a new phone link.' : `The server said ${r.status}.`;
    return { ok: false, final: r.status < 500 && r.status !== 429, why };
  } catch {
    return { ok: false, final: false, why: 'No connection. It’s saved and goes when you’re back online.' };
  }
}

async function flush() {
  const queue = load(QUEUE, []);
  if (!queue.length) return 0;
  const left = [];
  for (const item of queue) {
    const r = await send(item);
    if (!r.ok && !r.final) left.push(item);
  }
  save(QUEUE, left);
  return queue.length - left.length;
}

function render(note) {
  const root = document.getElementById('capture');
  const keys = load(KEYS, []);
  const bar = h('header', { class: 'flex items-center gap-3 bg-signal px-5 pb-4 pt-[max(16px,env(safe-area-inset-top))] text-white' },
    h('span', { class: 'rounded-[4px] bg-white p-1 text-[#121318]' }, flag('p', { h: 22, title: 'Papa: you' })),
    h('div', { class: 'min-w-0' }, h('div', { class: 'wide text-[18px] font-extrabold leading-tight' }, 'Send an idea'), h('div', { class: 'text-[13px] text-white/80' }, 'Backbone')));

  if (!keys.length) {
    root.replaceChildren(bar, h('main', { class: 'space-y-4 px-5 py-6 text-[15.5px]' },
      h('p', null, 'This phone has no key yet.'),
      h('p', { class: 'text-muted' }, 'In Backbone on your computer, open Integrations, add Phone, and open its phone link here (or tap “Set up this phone” if you’re signed in on this phone).'),
      h('p', { class: 'text-muted' }, 'A phone key can drop ideas into one mode. It can’t read anything back.')));
    return;
  }

  let current = keys.find((k) => k.id === load(LAST, '')) || keys[keys.length - 1];
  const share = new URLSearchParams(location.search);
  const sharedUrl = (share.get('url') || '').trim();
  const sharedText = [share.get('title') && share.get('text') ? share.get('title') : null, share.get('text')].filter(Boolean).join('\n').trim();
  if (share.toString()) history.replaceState(null, '', location.pathname);

  const text = h('textarea', { class: 'input min-h-[38dvh] text-[17px] leading-relaxed', placeholder: 'What’s the idea?', required: true, maxlength: 4000, autofocus: true, id: 'idea-text' });
  text.value = sharedText || '';
  const title = h('input', { class: 'input', maxlength: 120, placeholder: 'Optional: gets its own thread', id: 'idea-title' });
  const url = h('input', { class: 'input', type: 'url', inputmode: 'url', placeholder: 'https://…', id: 'idea-url', value: sharedUrl.startsWith('https://') ? sharedUrl : null });
  const picked = new Set();
  const forRow = h('div', { class: 'flex flex-wrap gap-2' });
  const modeRow = h('div', { class: 'flex flex-wrap gap-2' });
  const status = h('p', { class: 'min-h-[22px] text-[14.5px]', role: 'status' }, note || '');
  const queued = h('p', { class: 'text-[13px] text-muted' });
  const button = h('button', { class: 'btn btn-primary h-12 w-full text-[16px]', type: 'submit' }, '');

  function chip(label, on, onclick) {
    return h('button', { type: 'button', class: `rounded-full border-[1.5px] px-3.5 py-1.5 text-[14px] font-semibold transition-colors ${on ? 'border-ink bg-ink text-bg' : 'border-line text-ink'}`, 'aria-pressed': on ? 'true' : 'false', onclick }, label);
  }
  function paint() {
    button.textContent = `Send to ${current.mode}`;
    modeRow.replaceChildren(...(keys.length > 1 ? keys.map((k) => chip(k.mode, k.id === current.id, () => { current = k; save(LAST, k.id); picked.clear(); paint(); })) : []));
    modeRow.hidden = keys.length < 2;
    forRow.replaceChildren(...current.agents.map((a) => chip(`@${a}`, picked.has(a), () => { picked.has(a) ? picked.delete(a) : picked.add(a); paint(); })));
    forRow.parentElement && (forRow.parentElement.hidden = !current.agents.length);
    const n = load(QUEUE, []).length;
    queued.textContent = n ? `${n} waiting to send.` : '';
  }

  const form = h('form', { class: 'flex flex-1 flex-col gap-4 px-5 py-5', onsubmit: async (e) => {
    e.preventDefault();
    if (!text.value.trim()) return;
    const item = { id: uid(), key: current.id, text: text.value.trim(), title: title.value.trim(), url: url.value.trim(), for: [...picked] };
    button.disabled = true;
    status.textContent = 'Sending…';
    const r = await send(item);
    button.disabled = false;
    if (r.ok || !r.final) {
      if (!r.ok) save(QUEUE, [...load(QUEUE, []), item]);
      text.value = ''; title.value = ''; url.value = ''; picked.clear();
      status.textContent = r.ok ? `Sent to ${current.mode}${item.for.length ? `, for ${item.for.map((a) => `@${a}`).join(' and ')}` : ''}.` : r.why;
      paint();
      text.focus();
    } else {
      status.textContent = r.why;
    }
  } },
  modeRow,
  text,
  h('div', null, h('span', { class: 'label' }, 'For'), forRow),
  h('details', { class: 'rounded-[6px] border border-line px-3 py-2' }, h('summary', { class: 'cursor-pointer text-[14px] font-semibold text-muted' }, 'Title and link'),
    h('div', { class: 'mt-3 space-y-3' }, h('label', null, h('span', { class: 'label' }, 'Title'), title), h('label', null, h('span', { class: 'label' }, 'Link'), url))),
  h('div', { class: 'mt-auto space-y-2 pb-[env(safe-area-inset-bottom)]' }, status, button, queued,
    h('p', { class: 'text-[13px] text-faint' }, 'This phone can send ideas, not read them. ',
      h('button', { type: 'button', class: 'underline', onclick: () => {
        if (!confirm(`Remove the ${current.mode} key from this phone? Ideas waiting to send with it are dropped.`)) return;
        save(KEYS, keys.filter((k) => k.id !== current.id));
        save(QUEUE, load(QUEUE, []).filter((q) => q.key !== current.id));
        render('Key removed from this phone.');
      } }, 'Remove key'))));

  root.replaceChildren(bar, form);
  announce = (msg) => { status.textContent = msg; paint(); };
  paint();
}

const sentNote = (n) => { if (n) announce(`${n === 1 ? 'An idea' : `${n} ideas`} sent from the queue.`); };
takeKeyFromLink();
render();
flush().then(sentNote);
addEventListener('online', () => flush().then(sentNote));
addEventListener('hashchange', () => { if (takeKeyFromLink()) render('Key saved. This phone can now send ideas.'); });
