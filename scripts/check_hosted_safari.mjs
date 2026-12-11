import assert from 'node:assert/strict'
import { setTimeout } from 'node:timers/promises'

const driver = 'http://127.0.0.1:4444'
const host = 'https://riskfree-desk.pages.dev'

async function command(method, path, data) {
  const response = await fetch(`${driver}${path}`, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: data === undefined ? undefined : JSON.stringify(data),
    signal: AbortSignal.timeout(20_000),
  })
  const { value } = await response.json()
  if (!response.ok || value?.error) throw new Error(`${method} ${path} failed: ${value?.message ?? response.status}`)
  return value
}

const session = await command('POST', '/session', { capabilities: { alwaysMatch: { browserName: 'safari' } } })
const path = `/session/${session.sessionId}`

async function pageMatches(script) {
  for (let attempt = 0; attempt < 20; attempt++) {
    if (await command('POST', `${path}/execute/sync`, { script, args: [] })) return true
    await setTimeout(250)
  }
  return false
}

try {
  assert.equal(session.capabilities.browserName.toLowerCase(), 'safari')
  await command('POST', `${path}/url`, { url: `${host}/login` })
  assert.equal(await pageMatches(`
    if (!document.querySelector('main h1')?.textContent.includes('RiskFree Desk')) return false;
    const notice = Array.from(document.querySelectorAll('footer details')).find(
      item => item.querySelector('summary')?.textContent.includes('Educational-use disclaimer')
    );
    if (!notice) return false;
    notice.querySelector('summary').click();
    return notice.open && notice.textContent.includes('आभासी धन');
  `), true, 'The hosted login should show a working bilingual disclaimer')

  await command('POST', `${path}/url`, { url: `${host}/privacy` })
  assert.equal(await pageMatches(`
    return document.querySelector('main h1')?.textContent.includes('Privacy notice')
      && document.querySelector('[lang="hi"]')?.textContent.includes('गोपनीयता सूचना');
  `), true, 'The bilingual privacy notice should load on the deployed domain')

  console.log(`Hosted login and bilingual notices passed on Safari ${session.capabilities.browserVersion}`)
} finally {
  await command('DELETE', path)
}
