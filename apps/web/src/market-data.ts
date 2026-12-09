import type { RequestOptions } from './account-api'

export type MarketRequest = <T>(path: string, options?: RequestOptions) => Promise<T>
export const periods = ['1m', '3m', '5m', '15m', '30m', '1h', '1D'] as const
export type Period = typeof periods[number]
const seconds: Record<Period, number> = { '1m': 60, '3m': 180, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600, '1D': 86400 }
export type Asset = 'equity' | 'etf' | 'index' | 'forex' | 'crypto'

export interface Instrument {
  symbol: string
  name: string
  asset: Asset
  source: 'yfinance' | 'binance'
  currency: 'INR' | 'USDT' | 'points'
  tradable: boolean
  quote_per_units: number
  tick_size: string | null
  lot?: string | null
}

export interface MarketHours { status: 'open' | 'closed' | 'unknown'; next_open: string | null }
export interface Catalogue {
  instruments: Instrument[]
  crypto_streams: string[]
  sessions: Record<Asset, MarketHours>
}

export interface Bar { time: number; open: number; high: number; low: number; close: number; volume: number }
export interface History {
  symbol: string
  timeframe: Period
  candles: Bar[]
  approximate_limit_days: number | null
  history_limited: boolean
  possible_split: boolean
}

export function upsertBar(bars: Bar[], bar: Bar): Bar[] {
  const last = bars.at(-1)
  if (last && bar.time < last.time) return bars
  if (last?.time === bar.time) return [...bars.slice(0, -1), bar]
  return [...bars.slice(-499), bar]
}

export function yahooTick(bars: Bar[], at: number, price: number, period: Period, asset: Asset): Bar[] {
  if (!Number.isFinite(price) || price <= 0 || !Number.isFinite(at)) return bars
  const width = seconds[period]
  const ist = 19_800
  const start = asset === 'forex' ? 9 * 3600 : 9 * 3600 + 15 * 60
  const marketDay = Math.floor((at + ist) / 86400) * 86400
  const anchor = marketDay + start - ist
  const origin = asset === 'forex' ? 0 : anchor
  const time = period === '1D' ? marketDay : origin + Math.floor((at - origin) / width) * width
  const last = bars.at(-1)
  if (last?.time === time) {
    return upsertBar(bars, { ...last, high: Math.max(last.high, price), low: Math.min(last.low, price), close: price })
  }
  return upsertBar(bars, { time, open: price, high: price, low: price, close: price, volume: 0 })
}

const CACHE_KEY = 'rfd-market-history-v1'
const CACHE_SIZE = 350_000
type CacheEntry = { fetched: number; history: History }

function histories(): Record<string, CacheEntry> {
  try { return JSON.parse(sessionStorage.getItem(CACHE_KEY) ?? '{}') as Record<string, CacheEntry> }
  catch { return {} }
}

export function readHistory(key: string): CacheEntry | undefined {
  const entry = histories()?.[key]
  return entry && Date.now() - entry.fetched <= 5 * 60_000 && Array.isArray(entry.history?.candles) ? entry : undefined
}

export function saveHistory(key: string, history: History): void {
  try {
    const next = { ...histories(), [key]: { fetched: Date.now(), history } }
    const oldest = Object.keys(next).sort((a, b) => next[a].fetched - next[b].fetched)
    let json = JSON.stringify(next)
    while (json.length > CACHE_SIZE && oldest.length) {
      delete next[oldest.shift()!]
      json = JSON.stringify(next)
    }
    sessionStorage.setItem(CACHE_KEY, json)
  } catch { /* Private browsing can disable storage. */ }
}

export function apiSocketURL(): string {
  const url = new URL((import.meta.env.VITE_API_BASE || location.origin).replace(/\/$/, '') + '/ws/stream')
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return url.href
}
