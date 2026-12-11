import { expect, test } from '@playwright/test'
import type { Account } from '../src/account-api'

test('tabs serialize requests that rotate the shared session cookie', async ({ page, context }) => {
  let signalled!: () => void
  let release!: () => void
  const firstRequest = new Promise<void>(resolve => { signalled = resolve })
  const unblock = new Promise<void>(resolve => { release = resolve })
  let requests = 0
  await context.route('**/api/auth/refresh', async route => {
    requests += 1
    if (requests === 1) {
      signalled()
      await unblock
    }
    await route.fulfill({ status: 401, json: { detail: 'AUTH_REQUIRED' } })
  })
  const second = await context.newPage()
  try {
    await page.goto('/login')
    await firstRequest
    await second.goto('/login')
    await expect.poll(() => second.evaluate(async () =>
      (await navigator.locks.query()).pending?.some(lock => lock.name === 'riskfree-desk-session'),
    )).toBe(true)
    expect(requests).toBe(1)
  } finally {
    release()
  }
  await expect.poll(() => requests).toBe(2)
})

test('Google sign-in, resume onboarding and keep the session after reload', async ({ page, context, browserName }) => {
  let signedIn = false
  let requestedExport = false
  const account: Account = {
    user_id: 'user-fixture',
    wallet_id: 'wallet-fixture',
    display_name: 'Asha',
    avatar_url: null,
    language: 'en',
    ui_mode: null,
    experience: null,
    age_bracket: null,
    is_minor: false,
    consent_status: 'n/a',
    onboarding_step: 1,
    disclaimer_version: '2026-12-08',
    cash_paise: 50_000_000,
  }
  const session = () => ({ access_token: 'fixture-access', expires_in: 900, user: account })
  await context.route('https://accounts.google.com/gsi/client', (route) => route.fulfill({
    contentType: 'application/javascript',
    body: `
      let receive;
      window.google = { accounts: { id: {
        initialize: ({ callback }) => { receive = callback },
        renderButton: (target) => {
          const button = document.createElement('button')
          button.textContent = 'Sign in with Google'
          button.onclick = () => receive({ credential: 'google-fixture' })
          target.append(button)
        },
        prompt: () => { window.__oneTapPrompts = (window.__oneTapPrompts || 0) + 1 },
        cancel: () => {},
        disableAutoSelect: () => {},
      } } }
    `,
  }))
  await context.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    switch (path) {
      case '/api/auth/refresh': {
        // WebKit interception omits the Cookie header. Read the cookies scoped to the request URL.
        const cookies = await context.cookies(route.request().url())
        const hasRefresh = cookies.some(cookie => cookie.name === 'rfd_refresh' && cookie.value === 'fixture-refresh')
        return route.fulfill(signedIn && hasRefresh
          ? { json: session() } : { status: 401, json: { detail: 'AUTH_REQUIRED' } })
      }
      case '/api/portfolio':
        return route.fulfill({ json: { equity_paise: account.cash_paise, available_paise: account.cash_paise, margin_used_paise: 0 } })
      case '/api/instruments':
        return route.fulfill({ json: { instruments: [], sessions: {}, crypto_streams: [] } })
      case '/api/me/consents':
        return route.fulfill({ json: [] })
      case '/api/me/export':
        expect(route.request().headers().authorization).toBe('Bearer fixture-access')
        if (route.request().method() === 'POST') {
          expect(route.request().postDataJSON()).toEqual({ credential: 'google-fixture' })
          requestedExport = true
        }
        return route.fulfill({ json: requestedExport ? { id: 'archive', status: 'ready',
          requested_at: new Date().toISOString(), expires_at: '2026-12-11T00:00:00Z' } : null })
      case '/api/auth/google':
        expect(route.request().postDataJSON()).toEqual({ credential: 'google-fixture' })
        signedIn = true
        return route.fulfill({ json: session(), headers: {
          'Set-Cookie': 'rfd_refresh=fixture-refresh; HttpOnly; Path=/api/auth; SameSite=Lax',
        } })
      case '/api/auth/logout':
        expect(route.request().headers().authorization).toBe('Bearer fixture-access')
        signedIn = false
        return route.fulfill({ status: 204 })
      case '/api/onboarding/disclaimer':
        expect(route.request().postDataJSON()).toEqual({ version: account.disclaimer_version })
        account.onboarding_step = 2
        return route.fulfill({ json: account })
      case '/api/onboarding/answers': {
        const answers = route.request().postDataJSON()
        expect(answers).toEqual({ experience: 'new', language: 'hi', age_bracket: '18_24' })
        Object.assign(account, answers, { onboarding_step: 3 })
        return route.fulfill({ json: account })
      }
      case '/api/onboarding/mode':
        expect(route.request().postDataJSON()).toEqual({ ui_mode: 'simple' })
        Object.assign(account, { ui_mode: 'simple', onboarding_step: 4 })
        return route.fulfill({ json: account })
      default:
        return route.abort()
    }
  })

  await page.goto('/dashboard')
  await expect(page).toHaveURL(/\/login$/)
  expect(await page.evaluate(() => (window as Window & { __oneTapPrompts?: number }).__oneTapPrompts ?? 0)).toBe(0)
  await page.getByRole('button', { name: 'Sign in with Google' }).click()
  const dialog = page.getByRole('dialog')
  await expect(dialog.getByRole('heading', { name: 'IMPORTANT' })).toBeFocused()
  await expect.poll(async () => (await context.cookies()).some(cookie =>
    cookie.name === 'rfd_refresh' && cookie.httpOnly && cookie.path === '/api/auth',
  )).toBe(true)
  await expect(dialog.locator('[lang="hi"]')).toContainText('आभासी धन')
  await page.keyboard.press('Tab')
  await expect(dialog.locator('summary')).toBeFocused()
  // Safari uses Option-Tab to reach buttons with its default keyboard settings.
  await page.keyboard.press(browserName === 'webkit' ? 'Alt+Tab' : 'Tab')
  await expect(dialog.getByRole('button', { name: 'I Agree & Continue' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(dialog.getByRole('heading', { name: 'Welcome, Asha' })).toBeVisible()

  const second = await context.newPage()
  await second.goto('/dashboard')
  const resumed = second.getByRole('dialog')
  await expect(resumed.getByRole('heading', { name: 'Welcome, Asha' })).toBeVisible()
  await resumed.getByLabel('Trading experience').selectOption('new')
  await resumed.getByLabel('Language').selectOption('hi')
  await resumed.getByLabel('Age group').selectOption('18_24')
  await resumed.getByRole('button', { name: 'Continue' }).click()
  await expect(resumed.getByRole('button', { name: 'ट्रेडिंग शुरू करें' })).toBeDisabled()
  await resumed.getByRole('radio', { name: /सरल/ }).check()
  await resumed.getByRole('button', { name: 'ट्रेडिंग शुरू करें' }).click()
  await expect(second).toHaveURL(/\/dashboard$/)
  await second.reload()
  await expect(second.locator('header .nav-balance')).toBeVisible()
  await expect(second).toHaveURL(/\/dashboard$/)
  await expect(second.locator('header .nav-balance')).toContainText('₹5,00,000')
  await expect(second.locator('html')).toHaveAttribute('lang', 'hi')
  await second.getByRole('button', { name: 'मेरा डेटा' }).press('Enter')
  const privacy = second.getByRole('region', { name: 'मेरा डेटा' })
  await privacy.getByRole('button', { name: 'डेटा की प्रति माँगें' }).press('Enter')
  await privacy.getByRole('button', { name: 'Sign in with Google' }).press('Enter')
  await expect(privacy.getByRole('button', { name: 'ZIP डाउनलोड करें' })).toBeVisible()
  expect(requestedExport).toBe(true)
  await second.getByRole('button', { name: 'साइन आउट' }).click()
  await expect(second).toHaveURL(/\/login$/)
})
