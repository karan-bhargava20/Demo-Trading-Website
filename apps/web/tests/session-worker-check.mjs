import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import test from 'node:test'
import worker from '../public/_worker.js'

const origin = 'https://riskfree-desk.pages.dev'
const backend = 'https://riskfree-desk-api.onrender.com'

test('Pages invokes the worker only for session-cookie routes', async () => {
  const config = JSON.parse(await readFile(new URL('../public/_routes.json', import.meta.url), 'utf8'))
  assert.deepEqual(config.include, ['/api/auth/google', '/api/auth/refresh', '/api/auth/logout', '/api/me'])
  const request = new Request(`${origin}/dashboard`)
  const response = await worker.fetch(request, { ASSETS: { fetch: () => new Response('dashboard') } })
  assert.equal(await response.text(), 'dashboard')
})

test('refresh forwards only the session cookie and sends a private first-party cookie', async t => {
  t.mock.method(globalThis, 'fetch', (url, options) => {
    assert.equal(url.href, `${backend}/api/auth/refresh`)
    assert.equal(options.method, 'POST')
    assert.equal(options.headers.get('Origin'), origin)
    assert.equal(options.headers.get('Cookie'), 'rfd_refresh=fixture-old')
    assert.equal(options.redirect, 'manual')
    return Response.json({ access_token: 'fixture-access' }, { headers: {
      'Set-Cookie': 'rfd_refresh=fixture-new; HttpOnly; Path=/api/auth; SameSite=None; Secure',
    } })
  })
  const response = await worker.fetch(new Request(`${origin}/api/auth/refresh`, {
    method: 'POST', headers: { Origin: origin, Cookie: 'unrelated=fixture; rfd_refresh=fixture-old' },
  }))
  assert.equal(response.status, 200)
  assert.equal(response.headers.get('Cache-Control'), 'private, no-store')
  assert.equal(response.headers.get('Set-Cookie'),
    'rfd_refresh=fixture-new; HttpOnly; Path=/api/auth; SameSite=Lax; Secure')
})

test('account deletion forwards authorization and clears the first-party cookie', async t => {
  t.mock.method(globalThis, 'fetch', (url, options) => {
    assert.equal(url.href, `${backend}/api/me`)
    assert.equal(options.method, 'DELETE')
    assert.equal(options.headers.get('Authorization'), 'Bearer fixture-access')
    assert.equal(options.headers.get('Cookie'), null)
    return new Response(null, { status: 204, headers: {
      'Set-Cookie': 'rfd_refresh=""; HttpOnly; Max-Age=0; Path=/api/auth; SameSite=none; Secure',
    } })
  })
  const response = await worker.fetch(new Request(`${origin}/api/me`, {
    method: 'DELETE', headers: { Origin: origin, Authorization: 'Bearer fixture-access' },
  }))
  assert.equal(response.status, 204)
  assert.match(response.headers.get('Set-Cookie'), /Max-Age=0; Path=\/api\/auth; SameSite=Lax; Secure$/)
})

test('other origins and unsupported methods fail before contacting the backend', async t => {
  const upstream = t.mock.method(globalThis, 'fetch', () => { throw new Error('unexpected upstream request') })
  const url = `${origin}/api/auth/refresh`
  for (const headers of [{}, { Origin: 'https://other.example.test' }]) {
    assert.equal((await worker.fetch(new Request(url, { method: 'POST', headers }))).status, 403)
  }
  assert.equal((await worker.fetch(new Request(url))).status, 405)
  assert.equal(upstream.mock.callCount(), 0)
})
