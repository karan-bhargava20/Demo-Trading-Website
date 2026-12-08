import { expect, test } from '@playwright/test'

test('guardian link is consumed only after explicit consent', async ({ page }) => {
  const token = 'a'.repeat(43)
  let confirmations = 0
  await page.route('**/api/onboarding/guardian/confirm', (route) => {
    confirmations += 1
    expect(route.request().method()).toBe('POST')
    expect(route.request().postDataJSON()).toEqual({ token, approved: true })
    return route.fulfill({ status: 204 })
  })
  await page.goto(`/guardian-consent#${token}`)
  await expect(page).toHaveURL(/\/guardian-consent$/)
  const approve = page.getByRole('button', { name: /Confirm consent/ })
  await expect(approve).toBeDisabled()
  expect(confirmations).toBe(0)
  await page.getByRole('checkbox').check()
  await approve.click()
  await expect(page.getByRole('status')).toContainText('Consent confirmed')
  expect(confirmations).toBe(1)
})
