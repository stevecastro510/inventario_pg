// Service worker: guarda la aplicación en el teléfono para que abra sin señal.
// Los datos (API) nunca se guardan aquí: la app maneja su propia cola de cambios pendientes.
const VERSION = 'servicio-v2';
const ARCHIVOS = ['/', '/static/app.css', '/static/app.js', '/manifest.webmanifest', '/static/icon-192.png', '/static/icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(ARCHIVOS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/')) return;
  e.respondWith((async () => {
    const cache = await caches.open(VERSION);
    const guardado = await cache.match(e.request, { ignoreSearch: true });
    const red = fetch(e.request).then(r => { if (r.ok) cache.put(e.request, r.clone()); return r; }).catch(() => null);
    if (guardado) { e.waitUntil(red); return guardado; }          // rápido y funciona sin señal; se actualiza detrás
    const r = await red;
    return r || (e.request.mode === 'navigate' ? cache.match('/') : Response.error());
  })());
});
