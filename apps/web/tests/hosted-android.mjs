import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { _android as android } from '@playwright/test'

const [device] = await android.devices()
assert.ok(device, 'The Android test emulator must be connected')
assert.match(execFileSync('adb', ['shell', 'pm', 'path', 'com.android.chrome'], { encoding: 'utf8' }), /^package:/)

try {
  const browser = await device.launchBrowser({ args: ['--disable-fre'] })
  try {
    const page = await browser.newPage()
    await page.goto('https://riskfree-desk.pages.dev/login')
    assert.match(await page.evaluate(() => navigator.userAgent), /Android.*Chrome\//)
    await page.getByRole('heading', { name: 'RiskFree Desk' }).waitFor()
    const disclaimer = page.getByText('Educational-use disclaimer', { exact: true })
    await disclaimer.click()
    await page.locator('footer details[open] [lang="hi"]').waitFor()
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))

    await page.getByRole('link', { name: 'Privacy notice', exact: true }).click()
    await page.getByRole('heading', { name: 'Privacy notice', exact: true }).waitFor()
    assert.match(await page.locator('main [lang="hi"]').textContent(), /\p{Script=Devanagari}/u)
    console.log('Android Chrome public login, mobile layout and bilingual notices passed')
  } finally {
    await browser.close()
  }
} finally {
  await device.close()
}
