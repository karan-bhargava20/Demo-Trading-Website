import { expect, test } from '@playwright/test'
import type { Account } from '../src/account-api'
import { advancedChartTypes } from '../src/advanced-chart-types'
import { heikinAshi, kagi, lineBreak, pointFigure, rangeBars, renko } from '../src/advanced-chart-transforms'
import type { Bar, Instrument } from '../src/market-data'

const start = Date.UTC(2026, 11, 15, 5) / 1000
const fixture: Bar[] = [100, 104, 110, 107, 100, 91, 99].map((close, index) => ({
  time: start + index * 60, open: close - 1, high: close + 1, low: close - 2, close, volume: 10 + index,
}))

test('advanced transforms match reference sequences', () => {
  expect(heikinAshi(fixture).slice(0, 2).map(bar => [bar.open, bar.close])).toEqual([[99.5, 99.5], [99.5, 103.5]])
  expect(renko(fixture, 4).slice(0, 4).map(bar => [bar.open, bar.close]))
    .toEqual([[100, 104], [104, 108], [104, 100], [100, 96]])
  expect(lineBreak(fixture).map(bar => bar.close)).toEqual([100, 104, 110, 91])
  expect(kagi(fixture, 4).map(bar => [bar.open, bar.close])).toEqual([[100, 110], [110, 91], [91, 99]])
  expect(pointFigure(fixture, 2).map(bar => [bar.open, bar.close])).toEqual([[100, 110], [108, 92], [94, 98]])
  const ranges = rangeBars(fixture, 4)
  expect(ranges.length).toBeGreaterThan(2)
  expect(ranges.every(bar => bar.high - bar.low === 4)).toBe(true)
})

const account: Account = {
  user_id: 'learning-user', wallet_id: 'learning-wallet', display_name: 'Learning Fixture', avatar_url: null,
  language: 'en', ui_mode: 'advanced', experience: 'new', age_bracket: '18_24', is_minor: false,
  consent_status: 'n/a', onboarding_step: 4, disclaimer_version: '2026-12-08', cash_paise: 50_000_000,
}
const instrument: Instrument = {
  symbol: 'RELIANCE.NS', name: 'Reliance', asset: 'equity', source: 'yfinance',
  currency: 'INR', tradable: true, quote_per_units: 1, tick_size: null,
}
const stamp = new Date((start + 60) * 1000).toISOString()

test('journal edit, analytics, replay and expanded charts use their own controls', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  let entry = {
    id: 'reflection-id', trade_id: 'trade-id', symbol: 'RELIANCE.NS', side: 'buy', product: 'delivery',
    closed_at: stamp, realized_paise: 1299, notes: '', tags: [] as string[], auto_closed: true,
  }
  const replay = {
    id: 'replay-session', symbol: instrument.symbol, replay_timestamp: stamp,
    end_ts: new Date((start + 420) * 1000).toISOString(), speed: 1, playing: false,
    wallet: { cash_paise: 50_000_000, initial_paise: 50_000_000 }, positions: [], orders: [],
  }
  let advanced = false
  let submitted = false
  await page.route('**/api/**', async route => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    switch (pathname) {
      case '/api/auth/refresh': return route.fulfill({ json: { access_token: 'fixture', user: account } })
      case '/api/portfolio': return route.fulfill({ json: { equity_paise: 50_000_000, available_paise: 50_000_000, margin_used_paise: 0 } })
      case '/api/instruments': return route.fulfill({ json: { instruments: [instrument], sessions: {}, crypto_streams: [] } })
      case '/api/candles': return route.fulfill({ json: { candles: fixture, history_limited: false } })
      case '/api/journal': return route.fulfill({ json: { entries: [entry], next_cursor: null, insufficient_funds: [] } })
      case '/api/journal/reflection-id':
        expect(request.method()).toBe('PATCH')
        entry = { ...entry, ...request.postDataJSON() }
        return route.fulfill({ json: entry })
      case '/api/analytics':
        return route.fulfill({ json: { outcomes: 3, wins: 2, losses: 1, net_paise: 1000, win_rate_pct: 66.67,
          average_win_paise: 800, average_loss_paise: 600, expectancy_paise: 333, max_drawdown_paise: 600,
          current_rule_streak: 1, longest_rule_streak: 2, weekly_mistakes: { FOMO: 1 } } })
      case '/api/replay/sessions':
        return route.fulfill({ json: request.method() === 'POST' ? replay : [] })
      case '/api/replay/sessions/replay-session/candles':
        return route.fulfill({ json: { session: replay, candles: fixture.slice(0, advanced ? 2 : 1) } })
      case '/api/replay/sessions/replay-session/advance':
        expect(request.postDataJSON()).toEqual({})
        advanced = true
        return route.fulfill({ json: { session: replay, candles: fixture.slice(1, 2) } })
      case '/api/replay/sessions/replay-session/orders':
        submitted = true
        expect(request.headers()['idempotency-key']).toBeTruthy()
        expect(request.postDataJSON()).toMatchObject({ symbol: instrument.symbol, quantity: '1', type: 'market' })
        return route.fulfill({ status: 201, json: { id: 'replay-order' } })
      case '/api/usage/chart':
      case '/api/usage/learning': return route.fulfill({ status: 204 })
      default: return route.abort()
    }
  })
  await page.routeWebSocket('**/ws/stream', ws => {
    ws.onMessage(raw => {
      if (JSON.parse(String(raw)).op === 'auth') ws.send(JSON.stringify({ type: 'status', status: 'ready' }))
    })
  })
  await page.goto('/dashboard')
  await expect(page.getByRole('img', { name: 'Candlestick price chart' })).toBeVisible()
  await page.getByRole('button', { name: 'Trade journal' }).press('Enter')
  const journal = page.getByRole('region', { name: 'Trade journal' })
  await expect(journal.getByText('Auto-closed')).toBeVisible()
  await journal.getByRole('button', { name: 'Edit reflection' }).press('Enter')
  await journal.getByLabel('What did you learn?').fill('I followed the checklist.')
  await journal.getByRole('checkbox', { name: 'No plan' }).press('Space')
  await journal.getByRole('button', { name: 'Save reflection' }).press('Enter')
  await expect(journal.getByText('I followed the checklist.')).toBeVisible()
  await expect(journal.getByText('No plan')).toBeVisible()
  await page.getByRole('button', { name: 'Analytics', exact: true }).click()
  const analytics = page.getByRole('region', { name: 'Trade analytics' })
  await expect(analytics.getByText('66.67%')).toBeVisible()
  await analytics.getByText('Weekly review', { exact: true }).press('Enter')
  await expect(analytics.getByText('FOMO · 1')).toBeVisible()
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  const panel = page.getByRole('region', { name: 'Historical replay' })
  await panel.getByRole('button', { name: 'Start RELIANCE.NS' }).click()
  await panel.getByRole('button', { name: 'Next candle' }).click()
  await expect.poll(() => advanced).toBe(true)
  await panel.getByLabel('Quantity').fill('1')
  await panel.getByLabel('I understand this order may have no protective stop').check()
  await panel.getByRole('button', { name: 'Queue replay order' }).click()
  await expect.poll(() => submitted).toBe(true)
  await page.getByRole('button', { name: 'Replay', exact: true }).click()
  await page.getByRole('button', { name: 'Advanced charts' }).click()
  for (const kind of Object.keys(advancedChartTypes)) {
    await page.getByLabel('Chart type').selectOption(kind)
    await expect(page.getByRole('img', { name: `${kind.replaceAll('_', ' ')} price chart` })).toBeVisible()
  }
  await page.getByLabel('Chart type').selectOption('candles')
  const drawings = page.locator('details.market-drawing-tools')
  if (!(await drawings.evaluate(node => (node as HTMLDetailsElement).open))) await drawings.locator('summary').click()
  await drawings.getByLabel('Advanced drawing').selectOption('fib_retrace')
  await page.getByLabel('Fibonacci levels').fill('0, 0.5, 1')
  await page.getByRole('button', { name: 'Place point' }).click()
  await page.locator('.market-anchor').getByLabel('Price').fill('110')
  await page.getByRole('button', { name: 'Place point' }).click()
  await expect(drawings.getByLabel('Saved drawing').locator('option')).toHaveText(['Select drawing', 'Fibonacci Retracement 1'])
  await page.getByLabel('Fibonacci levels').fill('0.25, 0.75')
  await drawings.getByRole('button', { name: 'Apply levels' }).click()
  await expect(page.locator('body')).toBeVisible()
  expect(errors).toEqual([])
})
