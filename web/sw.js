// Keeps a copy of the PhoneBridge page on the iPhone, so that even if the PC's
// address has changed the page still opens and can look for the PC elsewhere.
const CACHE = 'phonebridge-v3';
const SHELL = ['/', '/static/app.js', '/static/style.css', '/static/worklet.js', '/static/manifest.json', '/icon.png'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin || e.request.method !== 'GET') return;
  const shell = e.request.mode === 'navigate' || SHELL.includes(url.pathname);
  if (!shell) return;
  // network first (always fresh), fall back to the saved copy when the PC can't be reached
  e.respondWith(
    fetch(e.request).then((res) => {
      if (res.ok) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(e.request.mode === 'navigate' ? '/' : e.request, copy));
      }
      return res;
    }).catch(() => caches.match(e.request.mode === 'navigate' ? '/' : e.request, { ignoreSearch: true }))
  );
});
