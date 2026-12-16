import { expect, test } from '@playwright/test'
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
  expect(confirmations).toBe(0)
  await panel.getByRole('checkbox', { name: 'I accept the stated risk' }).check()
  await confirm.click()
  await expect(panel.getByRole('status')).toContainText('Paper order filled at 100.05')
  expect(confirmations).toBe(1)
})
