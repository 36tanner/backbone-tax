// Backbone's service worker. It keeps the console's shell (page, script, styles, font) so the app opens
// fast and still opens with no signal. It never stores API answers: what you see is always live.
const VERSION = '__VERSION__';
const CACHE = `backbone-${VERSION}`;
const SHELL = ['/', '/static/fonts/archivo.woff2', '/static/favicon.svg'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k.startsWith('backbone-') && k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/mcp') || url.pathname === '/sw.js') return;

  // The page: always ask the server first (it names the current script), fall back to the copy we kept.
  if (req.mode === 'navigate') {
    if (url.pathname !== '/') return;
    event.respondWith(fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put('/', copy)); }
      return res;
    }).catch(() => caches.match('/')));
    return;
  }

  // Versioned files never change under the same URL, so the kept copy is the right one.
  if (url.pathname.startsWith('/static/') && (url.searchParams.has('v') || url.pathname.startsWith('/static/fonts/'))) {
    event.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return res;
    })));
    return;
  }

  // Everything else under /static: fresh when we can get it, the kept copy when offline.
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req)));
  }
});
