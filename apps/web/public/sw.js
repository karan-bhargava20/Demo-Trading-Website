const cacheName = 'riskfree-desk-static-v1'
const offlinePage = '/offline.html'

self.addEventListener('install', event => {
  event.waitUntil(caches.open(cacheName).then(cache => cache.add(offlinePage)))
})

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys
    .filter(key => key.startsWith('riskfree-desk-static-') && key !== cacheName)
    .map(key => caches.delete(key)))))
})

self.addEventListener('fetch', event => {
  const request = event.request
  const url = new URL(request.url)
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return
  if (request.mode === 'navigate') {
    event.respondWith(fetch(request).catch(async () => (await caches.match(offlinePage)) || Response.error()))
    return
  }
  if (!url.pathname.startsWith('/assets/') || url.search) return
  event.respondWith((async () => {
    const cache = await caches.open(cacheName)
    const existing = await cache.match(request)
    if (existing) return existing
    const response = await fetch(request)
    if (response.ok && response.type === 'basic') {
      await cache.put(request, response.clone())
      const keys = await cache.keys()
      if (keys.length > 40) await cache.delete(keys[0])
    }
    return response
  })())
})
