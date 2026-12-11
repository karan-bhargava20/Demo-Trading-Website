import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout } from 'node:timers/promises'
import { chromium } from '@playwright/test'

const site = 'https://riskfree-desk.pages.dev'
const debugEndpoint = 'http://127.0.0.1:9222'
const artifacts = process.env.RUNNER_TEMP ?? '.'
const evidence = join(artifacts, 'phase1d-android')
mkdirSync(evidence, { recursive: true })
const adb = (...args) => execFileSync('adb', args, { encoding: 'utf8', timeout: 8000 })
assert.match(adb('shell', 'pm', 'path', 'com.android.chrome'), /^package:/)
adb('shell', 'input', 'keyevent', 'KEYCODE_WAKEUP')
adb('shell', 'wm', 'dismiss-keyguard')
adb('shell', 'am', 'set-debug-app', '--persistent', 'com.android.chrome')
adb('shell', 'echo chrome --disable-fre --no-first-run --no-default-browser-check > /data/local/tmp/chrome-command-line')
adb('shell', 'am', 'force-stop', 'com.android.chrome')
const launch = adb('shell', 'am', 'start', '-W', '-a', 'android.intent.action.VIEW', '-d', `${site}/login`, 'com.android.chrome')
console.log(launch.trim())
assert.match(launch, /Status: ok/)
adb('forward', 'tcp:9222', 'localabstract:chrome_devtools_remote')

try {
  let chromeReady = false
  for (let attempt = 0; attempt < 25 && !chromeReady; attempt++) {
    const response = await fetch(`${debugEndpoint}/json/version`, { signal: AbortSignal.timeout(1500) }).catch(() => null)
    chromeReady = response?.ok === true
    if (!chromeReady) await setTimeout(500)
  }
  assert.ok(chromeReady, 'Android Chrome did not expose a browser session')
  const browser = await chromium.connectOverCDP(debugEndpoint, { timeout: 15_000 })
  try {
    const context = browser.contexts()[0]
    const page = context.pages()[0] ?? await context.newPage()
    page.setDefaultTimeout(12_000)
    await page.goto(`${site}/login`, { waitUntil: 'domcontentloaded' })
    assert.match(await page.evaluate(() => navigator.userAgent), /Android.*Chrome\//)
    await page.getByRole('heading', { name: 'RiskFree Desk' }).waitFor()
    const disclaimer = page.getByText('Educational-use disclaimer', { exact: true })
    await disclaimer.click()
    await page.locator('footer details[open] [lang="hi"]').waitFor()
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))

    await page.getByRole('link', { name: 'Privacy notice', exact: true }).click()
    await page.getByRole('heading', { name: 'Privacy notice', exact: true }).waitFor()
    assert.match(await page.locator('main [lang="hi"]').textContent(), /\p{Script=Devanagari}/u)
    await page.screenshot({ path: join(evidence, 'privacy-notice.png') })
    console.log('Android Chrome public login, mobile layout and bilingual notices passed')
  } finally {
    await browser.close()
  }
} catch (error) {
  const screen = execFileSync('adb', ['exec-out', 'screencap', '-p'], { timeout: 8000 })
  writeFileSync(join(evidence, 'last-screen.png'), screen)
  const activities = adb('shell', 'dumpsys', 'activity', 'activities')
  console.log(activities.split('\n').filter(line => /topResumedActivity|mResumedActivity/.test(line)).join('\n'))
  throw error
} finally {
  adb('forward', '--remove', 'tcp:9222')
}
