import { expect, test, type Page } from '@playwright/test'
import type { Account } from '../src/account-api'

const user: Account = {
  user_id: 'phase3-fixture', wallet_id: 'fixture-wallet', display_name: 'Paper Trader', avatar_url: null,
  language: 'en', ui_mode: 'advanced', experience: 'new', age_bracket: '18_24',
  is_minor: false, consent_status: 'n/a', onboarding_step: 4, disclaimer_version: '2026-12-08', cash_paise: 50_000_000,
}
const instrument = {
  symbol: 'RELIANCE.NS', name: 'Reliance', asset: 'equity', currency: 'INR', source: 'yfinance',
  tradable: true, quote_per_units: 1, tick_size: '0.05', lot: '1',
}
const candles = [{ time: 1797396900, open: 100, high: 102, low: 99, close: 101, volume: 60 }]

test('assistant requires consent and creates a paper order only from the confirmation tap', async ({ page }) => {
  const token = 'a'.repeat(43)
  let consented = false
  let confirmations = 0
  await page.route('**/api/**', async route => {
    const request = route.request()
    switch (new URL(request.url()).pathname) {
      case '/api/auth/refresh':
        return route.fulfill({ json: { access_token: 'fixture-token', user } })
      case '/api/instruments':
        return route.fulfill({ json: { instruments: [instrument], crypto_streams: [], sessions: {} } })
      case '/api/candles':
        return route.fulfill({ json: { candles } })
      case '/api/portfolio':
        return route.fulfill({ json: { equity_paise: 50_000_000 } })
      case '/api/agent/config':
        return route.fulfill({ json: { enabled: true, voice: false, consent: consented, version: '2026-12-16' } })
      case '/api/agent/consent':
        consented = true
        return route.fulfill({ status: 204 })
      case '/api/agent/chat': {
        expect(consented).toBe(true)
        expect(request.postDataJSON().text).toBe('Buy one Reliance in paper mode')
        const packet = [
          { type: 'action', name: 'set_timeframe', timeframe: '15m' },
          { type: 'proposal', token, expires_at: new Date(Date.now() + 60_000).toISOString(),
            order: { symbol: 'RELIANCE.NS', side: 'buy', product: 'delivery', quantity: '1', type: 'market' },
            preview: { price: '100.05', risk_pct: '1.5', requires_stop_ack: false, turnover_paise: 10005,
              fees: [{ name: 'Brokerage', paise: 20 }] } },
          { type: 'text', text: 'Review the paper order to confirm.' },
          { type: 'done' },
        ].map(event => `data: ${JSON.stringify(event)}\n\n`).join('')
        return route.fulfill({ contentType: 'text/event-stream', body: packet })
      }
      case '/api/agent/confirm':
        confirmations++
        expect(request.postDataJSON()).toEqual({ token, risk_ack: true, no_stop_ack: false })
        return route.fulfill({ status: 201, json: { status: 'filled', fill: { price: '100.05' } } })
      default:
        return route.fulfill({ status: 204 })
    }
  })
  await page.routeWebSocket('**/ws/stream', socket => {
    socket.onMessage(message => {
      if (JSON.parse(String(message)).op === 'auth') socket.send('{"type":"status","status":"ready"}')
    })
  })
  await page.goto('/dashboard')
  const controls = page.getByRole('region', { name: 'Market chart controls' })
  await controls.getByRole('button', { name: 'Assistant' }).click()
  const panel = page.getByRole('region', { name: 'Paper trading assistant' })
  await expect(panel.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await panel.getByRole('checkbox', { name: 'I agree to third-party AI processing' }).check()
  await panel.getByRole('button', { name: 'Continue' }).click()
  await expect(panel.getByRole('button', { name: 'Record voice' })).toHaveCount(0)
  await panel.getByLabel('Your message').fill('Buy one Reliance in paper mode')
  await panel.getByRole('button', { name: 'Send', exact: true }).click()
  const confirm = panel.getByRole('button', { name: 'Confirm paper order' })
  await expect(confirm).toBeDisabled()
  await expect(controls.getByLabel('Timeframe')).toHaveValue('15m')
  await expect(panel.getByRole('list', { name: 'Applied chart changes' })).toHaveText('Timeframe 15m')
  expect(confirmations).toBe(0)
  await panel.getByRole('checkbox', { name: 'I accept the stated risk' }).check()
  await confirm.click()
  await expect(panel.getByRole('status')).toContainText('Paper order filled at 100.05')
  expect(confirmations).toBe(1)
})

async function checkVoiceAndConfirmation(page: Page, browserFallback: boolean) {
  const reply = 'The Reliance chart is open. It uses 15-minute candles. You can now review the chart.'
  const token = 'b'.repeat(43)
  const speech: string[] = []
  let transcripts = 0
  let chats = 0
  let confirmations = 0
  let releaseFirstTranscript: () => void
  const firstTranscript = new Promise<void>(resolve => { releaseFirstTranscript = resolve })
  await page.addInitScript(() => {
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
      value: async () => new MediaStream(),
    })
    class TestRecorder {
      static isTypeSupported() { return true }
      state = 'inactive'
      mimeType = 'audio/webm;codecs=opus'
      ondataavailable?: (event: { data: Blob }) => void
      onstop?: () => void
      start() { this.state = 'recording' }
      stop() {
        this.state = 'inactive'
        this.ondataavailable?.({ data: new Blob(['test'], { type: this.mimeType }) })
        this.onstop?.()
      }
    }
    Object.defineProperty(window, 'MediaRecorder', { value: TestRecorder })
    Object.defineProperty(window, 'speechSynthesis', {
      value: {
        cancel() {},
        speak(utterance: SpeechSynthesisUtterance) {
          const calls: string[] = JSON.parse(sessionStorage.getItem('fixture-speech') ?? '[]')
          sessionStorage.setItem('fixture-speech', JSON.stringify([...calls, utterance.text]))
          utterance.onstart?.(new SpeechSynthesisEvent('start', { utterance }))
        },
      },
    })
    HTMLMediaElement.prototype.play = async function () {
      if (this.src.startsWith('blob:')) {
        setTimeout(() => {
          this.dispatchEvent(new Event('playing'))
          this.dispatchEvent(new Event('ended'))
        }, 0)
      }
    }
  })
  await page.route('**/api/**', async route => {
    switch (new URL(route.request().url()).pathname) {
      case '/api/auth/refresh':
        return route.fulfill({ json: { access_token: 'fixture-token', user } })
      case '/api/instruments':
        return route.fulfill({ json: { instruments: [instrument], crypto_streams: [], sessions: {} } })
      case '/api/candles':
        return route.fulfill({ json: { candles } })
      case '/api/agent/config':
        return route.fulfill({
          json: { enabled: true, voice: true, consent: true, version: '2026-12-16', chart_context: true },
        })
      case '/api/voice/stt':
        transcripts++
        if (transcripts === 1) await firstTranscript
        return route.fulfill({ json: { text: transcripts === 1 ? 'Show the Reliance chart.' : 'Confirm.', dropped_segments: 0 } })
      case '/api/agent/chat': {
        chats++
        expect(route.request().postDataJSON().chart_context).toEqual({
          symbol: 'RELIANCE.NS', timeframe: '30m',
        })
        const events: object[] = [{ type: 'text', text: chats === 1 ? reply : 'Review the paper order.' }]
        if (chats === 2) events.push({
          type: 'proposal', token, expires_at: new Date(Date.now() + 60_000).toISOString(),
          order: { symbol: 'RELIANCE.NS', side: 'buy', product: 'delivery', quantity: '1', type: 'market' },
          preview: { price: '100.05', risk_pct: null, requires_stop_ack: true, turnover_paise: 10005, fees: [] },
        })
        events.push({ type: 'done' })
        return route.fulfill({
          contentType: 'text/event-stream',
          body: events.map(event => `data: ${JSON.stringify(event)}\n\n`).join(''),
        })
      }
      case '/api/tts':
        speech.push(route.request().postDataJSON().text)
        if (browserFallback) return route.fulfill({ status: 503, json: { detail: 'AI_PROVIDER_UNAVAILABLE' } })
        return route.fulfill({ contentType: 'audio/mpeg', body: 'fixture audio' })
      case '/api/agent/confirm':
        confirmations++
        expect(route.request().postDataJSON()).toEqual({ token, risk_ack: false, no_stop_ack: true })
        return route.fulfill({ status: 201, json: { status: 'filled', fill: { price: '100.05' } } })
      default:
        return route.fulfill({ status: 204 })
    }
  })
  await page.routeWebSocket('**/ws/stream', socket => socket.onMessage(() => {}))
  await page.goto('/dashboard')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = page.getByRole('region', { name: 'Paper trading assistant' })
  const record = async () => {
    await panel.getByRole('button', { name: 'Record voice' }).click()
    const stop = panel.getByRole('button', { name: 'Stop recording' })
    await expect(stop).toBeVisible()
    await page.waitForTimeout(450)
    await stop.click()
  }
  const timing = page.waitForResponse(response => response.url().endsWith('/api/agent/voice-timing'))
  await record()
  await page.getByRole('region', { name: 'Market chart controls' }).getByLabel('Timeframe').selectOption('30m')
  releaseFirstTranscript!()
  await expect(panel.getByLabel('I heard:')).toHaveValue('Show the Reliance chart.')
  await expect(page.getByText(reply, { exact: true })).toBeVisible()
  expect((await timing).status()).toBe(204)
  expect(speech).toEqual([reply])
  const fallbackCalls = await page.evaluate(() => JSON.parse(sessionStorage.getItem('fixture-speech') ?? '[]'))
  expect(fallbackCalls).toEqual(browserFallback ? [reply] : [])

  await panel.getByLabel('Your message').fill('Buy one Reliance in paper mode')
  await panel.getByRole('button', { name: 'Send', exact: true }).click()
  const card = panel.getByRole('region', { name: 'Confirm paper order' })
  await expect(card).toBeVisible()
  await record()
  await expect(panel.getByRole('status')).toHaveText('Review the proposal and tap Confirm paper order to place it.')
  await expect(card).toBeVisible()
  expect(chats).toBe(2)
  expect(confirmations).toBe(0)
  await card.getByLabel('I understand this order has no protective stop').check()
  await card.getByRole('button', { name: 'Confirm paper order' }).click()
  await expect(panel.getByRole('status')).toHaveText('Paper order filled at 100.05.')
  expect(confirmations).toBe(1)
}

test('one Fish clip plays and spoken confirmation leaves the proposal pending', async ({ page }) => {
  await checkVoiceAndConfirmation(page, false)
})

test('one browser utterance plays when Fish is unavailable', async ({ page }) => {
  await checkVoiceAndConfirmation(page, true)
})

test('denied microphone permission hides voice controls and allows typed chat', async ({ page }) => {
  await page.addInitScript(() => {
    const query = navigator.permissions.query.bind(navigator.permissions)
    Object.defineProperty(navigator.permissions, 'query', {
      value: async (descriptor: PermissionDescriptor) => {
        if (descriptor.name !== 'microphone') return query(descriptor)
        return Object.assign(new EventTarget(), { state: 'denied' })
      },
    })
  })
  await page.route('**/api/**', async route => {
    switch (new URL(route.request().url()).pathname) {
      case '/api/auth/refresh':
        return route.fulfill({ json: { access_token: 'fixture-token', user } })
      case '/api/instruments':
        return route.fulfill({ json: { instruments: [instrument], crypto_streams: [], sessions: {} } })
      case '/api/candles':
        return route.fulfill({ json: { candles } })
      case '/api/agent/config':
        return route.fulfill({ json: { enabled: true, voice: true, consent: true, version: '2026-12-16' } })
      case '/api/agent/chat':
        expect(route.request().postDataJSON().voice).toBe(false)
        return route.fulfill({
          contentType: 'text/event-stream',
          body: 'data: {"type":"text","text":"A candlestick shows price movement."}\n\ndata: {"type":"done"}\n\n',
        })
      default:
        return route.fulfill({ status: 204 })
    }
  })
  await page.routeWebSocket('**/ws/stream', socket => socket.onMessage(() => {}))
  await page.goto('/dashboard')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = page.getByRole('region', { name: 'Paper trading assistant' })
  await expect(panel.getByRole('button', { name: 'Record voice' })).toHaveCount(0)
  await expect(panel.getByRole('button', { name: 'Mute voice' })).toHaveCount(0)
  await panel.getByLabel('Your message').fill('Explain a candlestick.')
  await panel.getByRole('button', { name: 'Send', exact: true }).click()
  await expect(panel.getByText('A candlestick shows price movement.')).toBeVisible()
})
