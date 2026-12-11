const apiOrigin = 'https://riskfree-desk-api.onrender.com'
const routes = new Map([
  ['/api/auth/google', 'POST'],
  ['/api/auth/refresh', 'POST'],
  ['/api/auth/logout', 'POST'],
  ['/api/me', 'DELETE'],
])

function sessionHeaders() {
  return new Headers({
    'Cache-Control': 'private, no-store',
    'Strict-Transport-Security': 'max-age=31536000',
    'X-Content-Type-Options': 'nosniff',
  })
}

function reject(status, detail) {
  return Response.json({ detail }, { status, headers: sessionHeaders() })
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url)
    const method = routes.get(url.pathname)
    if (!method) return env.ASSETS.fetch(request)
    if (request.method !== method) return reject(405, 'METHOD_NOT_ALLOWED')
    if (request.headers.get('Origin') !== url.origin) return reject(403, 'ORIGIN_NOT_ALLOWED')

    const upstreamHeaders = new Headers({ Origin: url.origin })
    for (const name of ['Content-Type', 'User-Agent', 'Authorization']) {
      const value = request.headers.get(name)
      if (value) upstreamHeaders.set(name, value)
    }
    if (url.pathname === '/api/auth/refresh' || url.pathname === '/api/auth/logout') {
      const refresh = request.headers.get('Cookie')?.split(';')
        .map(cookie => cookie.trim()).find(cookie => cookie.startsWith('rfd_refresh='))
      if (refresh) upstreamHeaders.set('Cookie', refresh)
    }

    let upstream
    try {
      upstream = await fetch(new URL(url.pathname, apiOrigin), {
        method,
        headers: upstreamHeaders,
        body: request.body,
        redirect: 'manual',
      })
    } catch {
      return reject(502, 'ACCOUNT_SERVICE_UNAVAILABLE')
    }
    if (upstream.status >= 300 && upstream.status < 400) return reject(502, 'ACCOUNT_SERVICE_UNAVAILABLE')

    const headers = sessionHeaders()
    for (const name of ['Content-Type', 'Retry-After']) {
      const value = upstream.headers.get(name)
      if (value) headers.set(name, value)
    }
    const cookie = upstream.headers.get('Set-Cookie')
    if (cookie?.startsWith('rfd_refresh=') && !/;\s*Domain=/i.test(cookie)) {
      headers.set('Set-Cookie', cookie.replace(/;\s*SameSite=None\b/i, '; SameSite=Lax'))
    }
    return new Response(upstream.body, { status: upstream.status, headers })
  },
}
