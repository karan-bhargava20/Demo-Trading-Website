const cacheName = 'riskfree-desk-static-v2'
const offlinePage = '/offline.html'

async function cacheOfflinePage() {
  const response = await fetch(offlinePage, { cache: 'reload' })
  if (!response.ok || new URL(response.url).origin !== self.location.origin) {
    throw new Error('The offline page could not be cached')
  }
  // Pages redirects HTML URLs. Offline navigation needs a response without redirect metadata.
  const headers = new Headers(response.headers)
  headers.delete('Content-Encoding')
  headers.delete('Content-Length')
  const cache = await caches.open(cacheName)
  await cache.put(offlinePage, new Response(response.body, { headers }))
}

self.addEventListener('install', event => {
  event.waitUntil(cacheOfflinePage())
})

self.addEventListener('activate', event => {
  event.waitUntil(caches.keys().then(keys => Promise.all(keys
    .filter(key => key.startsWith('riskfree-desk-static-') && key !== cacheName)
    .map(key => caches.delete(key)))).then(() => self.clients.claim()))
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
