import { expect, test } from '@playwright/test'
import type { Account } from '../src/account-api'
import { yahooTick, type Bar, type Instrument } from '../src/market-data'
import { indicatorPoints } from '../src/market-indicators'

const account: Account = {
  user_id: 'market-fixture-user', wallet_id: 'market-fixture-wallet', display_name: 'Market Fixture', avatar_url: null,
  language: 'en', ui_mode: 'advanced', experience: 'new', age_bracket: '18_24', is_minor: false,
  consent_status: 'n/a', onboarding_step: 4, disclaimer_version: '2026-12-08', cash_paise: 50_000_000,
}
const instruments: Instrument[] = [
  { symbol: 'RELIANCE.NS', name: 'Reliance', asset: 'equity', source: 'yfinance', currency: 'INR', tradable: true, quote_per_units: 1, tick_size: null },
  { symbol: '^NSEI', name: 'Nifty 50', asset: 'index', source: 'yfinance', currency: 'points', tradable: false, quote_per_units: 1, tick_size: null },
  { symbol: 'JPYINR=X', name: 'JPY / INR', asset: 'forex', source: 'yfinance', currency: 'INR', tradable: true, quote_per_units: 100, tick_size: '0.0025', lot: '100000' },
  { symbol: 'BTCUSDT', name: 'Bitcoin', asset: 'crypto', source: 'binance', currency: 'USDT', tradable: true, quote_per_units: 1, tick_size: '0.01' },
]

function bars(close: number): Bar[] {
  const start = Date.UTC(2026, 11, 8, 4, 15) / 1000
  return Array.from({ length: 100 }, (_, i) => {
    const price = close - (99 - i) / 100
    return { time: start + i * 300, open: price - 0.02, high: price + 0.04, low: price - 0.04, close: price, volume: 100 + i }
  })
}

test('indicator reference values and IST candle rollover', () => {
  const fixture = bars(30).slice(0, 30).map((bar, i) => ({ ...bar, open: i + 1, close: i + 1 }))
  expect(indicatorPoints('SMA', fixture)[0].value).toBe(10.5)
  expect(indicatorPoints('EMA', fixture).at(-1)?.value).toBeCloseTo(20.5)
  expect(indicatorPoints('RSI', fixture)[0].value).toBe(100)
  expect(indicatorPoints('Volume', fixture)[0].value).toBe(100)
  const time = Date.UTC(2026, 11, 8, 3, 45) / 1000
  const old = [{ ...fixture[0], time }]
  const update = yahooTick(old, time + 59, 5, '1h', 'equity')
  expect(update).toHaveLength(1)
  expect(update[0].close).toBe(5)
  const rollover = yahooTick(update, time + 3600, 7, '1h', 'equity')
  expect(rollover).toHaveLength(2)
  expect(rollover[1]).toEqual({ time: time + 3600, open: 7, high: 7, low: 7, close: 7, volume: 0 })
})

test('order ticket previews normalized yen and submits terms with an idempotency key', async ({ page }, info) => {
  let submissions = 0
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const empty = { equity_paise: 50_000_000, cash_paise: 50_000_000, available_paise: 50_000_000,
      margin_used_paise: 0, reserved_paise: 0, day_pnl_paise: 0, realized_paise: 0, positions: [], reset_presets: [25000] }
    if (path === '/api/auth/refresh') return route.fulfill({ json: { access_token: 'local-fixture-token', user: account } })
    if (path === '/api/instruments') return route.fulfill({ json: { instruments, crypto_streams: [], sessions: {} } })
    if (path === '/api/portfolio') return route.fulfill({ json: empty })
    if (path === '/api/candles') return route.fulfill({ json: { candles: bars(55.45), history_limited: false } })
    if (path === '/api/notifications' || (path === '/api/orders' && request.method() === 'GET')) return route.fulfill({ json: [] })
    if (path === '/api/orders/preview') {
      expect(request.postDataJSON()).toEqual({ symbol: 'JPYINR=X', side: 'buy', product: 'forex',
        quantity: '100000', type: 'market', validity: 'DAY' })
      return route.fulfill({ json: { price: '55.4500', turnover_paise: 5_545_000, reserved_paise: 556_499,
        fees: [{ name: 'Brokerage', paise: 1664, provenance: 'simulated' }], requires_stop_ack: true,
        risk_pct: null, quote_per_units: 100, spread_bps: '2', slippage_bps: '1' } })
    }
    if (path === '/api/orders' && request.method() === 'POST') {
      submissions++
      expect(request.headers()['idempotency-key']).toBeTruthy()
      expect(request.postDataJSON()).toEqual({ symbol: 'JPYINR=X', side: 'buy', product: 'forex',
        quantity: '100000', type: 'market', validity: 'DAY', risk_ack: false, no_stop_ack: true })
      return route.fulfill({ status: 201, json: { id: 'fixture-order', status: 'filled', fill: { price: '55.4575' } } })
    }
    return route.abort()
  })
  await page.routeWebSocket('**/ws/stream', ws => {
    ws.onMessage(raw => {
      if (JSON.parse(String(raw)).op === 'auth') ws.send(JSON.stringify({ type: 'status', status: 'ready' }))
    })
  })
  await page.goto('/dashboard')
  const chart = page.getByRole('region', { name: 'Market chart controls' })
  if (info.project.name === 'mobile') await chart.getByRole('button', { name: 'Watchlist' }).click()
  const watchlist = info.project.name === 'mobile' ? page.getByRole('dialog') : page.getByRole('complementary', { name: 'Watchlist' })
  await watchlist.getByRole('button', { name: /JPY \/ INR JPYINR/ }).click()
  await chart.getByRole('button', { name: 'Trade & portfolio' }).click()
  const trading = page.getByRole('region', { name: 'Trading and portfolio' })
  await expect(trading.getByLabel('Quantity')).toHaveValue('100000')
  await trading.getByRole('button', { name: 'Preview costs' }).press('Enter')
  await expect(trading).toContainText('55.4500 INR per 100 JPY')
  await expect(trading).toContainText('₹55,450.00')
  const submit = trading.getByRole('button', { name: 'Place paper order' })
  await expect(submit).toBeDisabled()
  const acknowledgement = trading.getByRole('checkbox', { name: /no protective stop/ })
  await acknowledgement.press('Space')
  await expect(acknowledgement).toBeChecked()
  await submit.press('Enter')
  await expect(trading).toContainText('Filled at 55.4575 INR per 100 JPY.')
  expect(submissions).toBe(1)
  expect(await trading.evaluate(node => node.scrollWidth <= node.clientWidth + 1)).toBe(true)
})

test('order ticket fills the server suggested quantity and shows risk to reward', async ({ page }) => {
  await page.route('**/api/**', async route => {
    const request = route.request()
    switch (new URL(request.url()).pathname) {
      case '/api/auth/refresh':
        return route.fulfill({ json: { access_token: 'local-fixture-token', user: account } })
      case '/api/instruments':
        return route.fulfill({ json: { instruments: [instruments[0]], crypto_streams: [], sessions: {} } })
      case '/api/portfolio':
        return route.fulfill({ json: { equity_paise: 50_000_000, available_paise: 50_000_000, positions: [] } })
      case '/api/candles':
        return route.fulfill({ json: { candles: bars(100), history_limited: false } })
      case '/api/notifications':
        return route.fulfill({ json: [] })
      case '/api/orders/size':
        expect(request.postDataJSON()).toMatchObject({ symbol: 'RELIANCE.NS', stop_loss: '90', take_profit: '120' })
        expect(request.postDataJSON()).not.toHaveProperty('quantity')
        return route.fulfill({ json: { price: '100', risk_entry_price: '100', suggested_quantity: '500',
          turnover_paise: 5_000_000, reserved_paise: 5_000_000, fees: [], risk_pct: '1', spread_bps: '1', slippage_bps: '1' } })
      default:
        return route.abort()
    }
  })
  await page.routeWebSocket('**/ws/stream', ws => {
    ws.onMessage(raw => {
      if (JSON.parse(String(raw)).op === 'auth') ws.send(JSON.stringify({ type: 'status', status: 'ready' }))
    })
  })
  await page.goto('/dashboard')
  await page.getByRole('button', { name: 'Trade & portfolio' }).click()
  const ticket = page.getByRole('region', { name: 'Trading and portfolio' })
  await ticket.getByLabel('Protective stop').fill('90')
  await ticket.getByLabel('Bracket target').fill('120')
  await ticket.getByRole('button', { name: 'Preview costs' }).click()
  await expect(ticket.getByLabel('Quantity')).toHaveValue('500')
  await expect(ticket.getByText('Risk to reward 1:2.00')).toBeVisible()
})

test('market workspace supports the approved controls and pauses hidden charts', async ({ page }, info) => {
  let user = { ...account }
  let requests = 0
  let socketCount = 0
  let cryptoSocketCount = 0
  let cryptoHistoryAvailable = true
  const events: string[] = []
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    switch (url.pathname) {
      case '/api/auth/refresh': return route.fulfill({ json: { access_token: 'local-fixture-token', user } })
      case '/api/portfolio': return route.fulfill({ json: { equity_paise: 55_000_000, available_paise: 50_000_000, margin_used_paise: 500_000 } })
      case '/api/instruments': return route.fulfill({ json: { instruments, crypto_streams: ['wss://stream.binance.com:9443'], sessions: {} } })
      case '/api/candles': {
        requests++
        const symbol = url.searchParams.get('symbol')
        if (symbol === 'BTCUSDT' && !cryptoHistoryAvailable) {
          return route.fulfill({ status: 503, json: { detail: 'PRICE_UNAVAILABLE' } })
        }
        return route.fulfill({ json: {
          symbol, timeframe: url.searchParams.get('timeframe'), candles: bars(symbol === 'JPYINR=X' ? 55.45 : 1200),
          approximate_limit_days: 60, history_limited: false, possible_split: false,
        } })
      }
      case '/api/usage/chart':
        events.push(route.request().postDataJSON().event)
        return route.fulfill({ status: 204 })
      case '/api/me':
        user = { ...user, ...route.request().postDataJSON() }
        return route.fulfill({ json: user })
      default: return route.abort()
    }
  })
  await page.routeWebSocket('**/ws/stream', ws => {
    socketCount++
    ws.onMessage(raw => {
      const data = JSON.parse(String(raw))
      if (data.op === 'auth') {
        expect(data.token).toBe('local-fixture-token')
        ws.send(JSON.stringify({ type: 'status', status: 'ready' }))
      } else if (data.op === 'sub') {
        ws.send(JSON.stringify({ type: 'status', symbol: data.symbol, status: 'closed' }))
      }
    })
  })
  await page.routeWebSocket('wss://stream.binance.com:9443/ws/btcusdt@kline_5m', ws => {
    cryptoSocketCount++
    const t = bars(1200).at(-1)!.time * 1000
    ws.send(JSON.stringify({ s: 'BTCUSDT', e: 'kline', k: { i: '5m', t, o: '1200', h: '1210', l: '1199', c: '1201', v: '150' } }))
  })
  await page.goto('/dashboard')
  const panel = page.getByRole('region', { name: 'Market chart controls' })
  await expect(page.locator('.nav-balance')).toContainText('₹5,50,000')
  await expect(panel.getByRole('img', { name: 'Candlestick price chart' })).toBeVisible()
  await expect(panel.getByText('Market closed')).toBeVisible()
  const mobile = info.project.name === 'mobile'
  const list = mobile ? page.getByRole('dialog', { name: 'Watchlist' }) : page.getByRole('complementary', { name: 'Watchlist' })
  if (mobile) await panel.getByRole('button', { name: 'Watchlist' }).click()
  await list.getByLabel('Search instruments').fill('JPY')
  await list.getByRole('button', { name: 'Favourite JPY / INR' }).click()
  await list.getByLabel('Category').selectOption('favourites')
  await list.getByRole('button', { name: /JPY \/ INR JPYINR/ }).click()
  await expect(panel).toContainText('55.4500')
  await expect(panel).toContainText('INR per 100 JPY')
  await expect(panel.getByLabel('Chart type').locator('option')).toHaveText(['Candlestick', 'Line'])
  await panel.getByLabel('Chart type').selectOption('line')
  await expect(panel.getByRole('img', { name: 'Line price chart' })).toBeVisible()
  await panel.getByRole('button', { name: 'Indicators' }).click()
  await panel.getByRole('button', { name: 'RSI', exact: true }).click()
  if (mobile) await panel.getByText('Drawings', { exact: true }).click()
  await panel.getByRole('button', { name: 'Horizontal Line' }).click()
  await panel.getByRole('button', { name: 'Place point' }).click()
  await expect(panel.getByLabel('Saved drawing')).toContainText('Horizontal Line 1')
  await panel.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect(panel.getByLabel('Saved drawing')).toHaveCount(0)
  await panel.getByRole('button', { name: 'Undo' }).click()
  await expect(panel.getByLabel('Saved drawing')).toContainText('Horizontal Line 1')
  await panel.getByLabel('Timeframe').selectOption('15m')
  await expect.poll(() => events).toEqual(expect.arrayContaining(['chart_type_changed', 'indicator_added', 'drawing_used', 'timeframe_changed']))
  await panel.getByLabel('Layout').selectOption('simple')
  await expect(panel.getByRole('button', { name: 'Horizontal Line' })).toHaveCount(0)
  await panel.getByLabel('Timeframe').selectOption('5m')
  if (mobile) await panel.getByRole('button', { name: 'Watchlist' }).click()
  await list.getByLabel('Category').selectOption('index')
  await list.getByLabel('Search instruments').fill('')
  await list.getByRole('button', { name: 'Nifty 50 View only' }).click()
  await expect(panel).toContainText('Index charts are view only.')
  if (mobile) await panel.getByRole('button', { name: 'Watchlist' }).click()
  await list.getByLabel('Category').selectOption('crypto')
  await list.getByRole('button', { name: /Bitcoin BTCUSDT/ }).click()
  await expect.poll(() => cryptoSocketCount).toBe(1)
  await expect(panel).toContainText('Updating')
  const count = requests
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: true })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect(panel.getByRole('img')).toHaveCount(0)
  await expect(panel).toContainText('Chart paused')
  expect(requests).toBe(count)
  cryptoHistoryAvailable = false
  await page.evaluate(() => {
    Object.defineProperty(document, 'hidden', { configurable: true, value: false })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await expect.poll(() => requests).toBeGreaterThan(count)
  await expect(panel.getByRole('img', { name: 'Line price chart' })).toBeVisible()
  await expect(panel).toContainText('History is temporarily unavailable.')
  await expect(panel.getByRole('button', { name: 'Retry history' })).toBeVisible()
  expect(socketCount).toBeGreaterThan(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)

  if (mobile && process.env.PHASE1B_PERF_PROFILE === '1') {
    const canvas = panel.getByRole('img', { name: 'Line price chart' })
    await canvas.scrollIntoViewIfNeeded()
    const before = await canvas.screenshot()
    const box = await canvas.boundingBox()
    if (!box) throw new Error('The chart is outside the mobile viewport')
    const cdp = await page.context().newCDPSession(page)
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })
    try {
      const [fps] = await Promise.all([
        page.evaluate(() => new Promise<number>(resolve => {
          let frameCount = 0
          const begin = performance.now()
          function frame(at: number) {
            frameCount++
            if (at - begin >= 1500) resolve(frameCount * 1000 / (at - begin))
            else requestAnimationFrame(frame)
          }
          requestAnimationFrame(frame)
        })),
        cdp.send('Input.synthesizePinchGesture', {
          x: box.x + box.width / 2, y: box.y + box.height / 2,
          scaleFactor: 1.5, relativeSpeed: 150, gestureSourceType: 'touch',
        }),
      ])
      console.log(`360 px touch profile, 4× CPU slowdown: ${fps.toFixed(1)} fps during pinch`)
      expect(fps).toBeGreaterThanOrEqual(30)
      expect((await canvas.screenshot()).equals(before)).toBe(false)
    } finally {
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 })
      await cdp.detach()
    }
  }
})
