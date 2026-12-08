import { expect, test } from '@playwright/test'

test('returning browser may try One Tap without hiding the Google button', async ({ page, context }) => {
  await context.addInitScript(() => localStorage.setItem('riskfree-desk-session-seen', '1'))
  await context.route('https://accounts.google.com/gsi/client', (route) => route.fulfill({
    contentType: 'application/javascript',
    body: `window.google = { accounts: { id: {
      initialize: () => {},
      renderButton: (target) => { target.textContent = 'Sign in with Google' },
      prompt: () => { window.__oneTapPrompts = (window.__oneTapPrompts || 0) + 1 },
      cancel: () => {},
      disableAutoSelect: () => {},
    } } }`,
  }))
  await context.route('**/api/auth/refresh', (route) => route.fulfill({
    status: 401, json: { detail: 'AUTH_REQUIRED' },
  }))
  await page.goto('/login')
  await expect(page.getByText('Sign in with Google')).toBeVisible()
  expect(await page.evaluate(() => (window as Window & { __oneTapPrompts?: number }).__oneTapPrompts)).toBe(1)
})
