import { useEffect, useState } from 'react'
import { apiSocketURL, readHistory, saveHistory, upsertBar, yahooTick } from './market-data'
import type { Bar, History, Instrument, MarketRequest, Period } from './market-data'

type Result = {
  key: string; candles: Bar[]; history?: History;
  status: 'loading' | 'live' | 'closed' | 'delayed' | 'unavailable' | 'unknown';
  cached: boolean;
  historyUnavailable?: boolean;
}

export function useMarketData(
  item: Instrument | undefined, period: Period, request: MarketRequest, getToken: () => string | undefined,
  renewToken: () => Promise<string>, cryptoStreams: string[], retry: number,
) {
  const [visible, setVisible] = useState(() => !document.hidden)
  const [result, setResult] = useState<Result>()
  const key = item ? `${item.symbol}:${period}` : ''

  useEffect(() => {
    const update = () => setVisible(!document.hidden)
    document.addEventListener('visibilitychange', update)
    return () => document.removeEventListener('visibilitychange', update)
  }, [])

  useEffect(() => {
    if (!item || !visible) return
    const selected = item
    const crypto = item.source === 'binance'
    const controller = new AbortController()
    let socket: WebSocket | undefined
    let reconnect: number | undefined
    let pulse: number | undefined
    let watchdog: number | undefined
    let attempts = 0
    let endpoint = 0
    let lastMessage = Date.now()
    let loading = false
    let revision = 0
    let state: Result = { key, candles: [], status: 'loading', cached: false }
    const usable = () => !controller.signal.aborted && !document.hidden

    function publish(next: Partial<Result>) {
      if (!usable()) return
      state = { ...state, ...next }
      setResult(state)
    }

    async function backfill() {
      if (loading || !usable()) return
      loading = true
      const start = revision
      try {
        const query = new URLSearchParams({ symbol: selected.symbol, timeframe: period, limit: '400' })
        const history = await request<History>(`/candles?${query}`, { signal: controller.signal })
        if (!usable()) return
        const last = history.candles.at(-1)?.time ?? -1
        const buffered = revision === start ? [] : state.candles.filter(bar => bar.time >= last)
        const data = buffered.reduce(upsertBar, history.candles)
        if (data.length === 0) {
          publish({ status: state.candles.length ? state.status : 'unavailable', historyUnavailable: true })
          return
        }
        saveHistory(key, history)
        publish({ candles: data, history, cached: false, historyUnavailable: false,
                  status: ['loading', 'unavailable'].includes(state.status) ? 'delayed' : state.status })
      } catch {
        if (usable()) publish({ status: state.candles.length ? state.status : 'unavailable', historyUnavailable: true })
      } finally {
        loading = false
      }
    }

    function openSocket() {
      if (!usable()) return
      if (crypto && !cryptoStreams.length) return
      const base = crypto ? cryptoStreams[endpoint % cryptoStreams.length] : apiSocketURL()
      const url = crypto ? `${base}/ws/${selected.symbol.toLowerCase()}@kline_${period.toLowerCase()}` : base
      const current = new WebSocket(url)
      socket = current
      lastMessage = Date.now()
      current.onopen = () => {
        if (!usable()) return
        if (!crypto) current.send(JSON.stringify({ op: 'auth', token: getToken() ?? '' }))
        if (attempts > 0) void backfill()
      }
      current.onmessage = ({ data }) => {
        if (!usable() || socket !== current) return
        try {
          const message = JSON.parse(String(data))
          if (crypto) {
            if (message.s !== selected.symbol || message.e !== 'kline' || message.k?.i !== period.toLowerCase()) return
            const k = message.k
            const bar = { time: Number(k.t) / 1000, open: Number(k.o), high: Number(k.h), low: Number(k.l),
                          close: Number(k.c), volume: Number(k.v) }
            if (!Object.values(bar).every(Number.isFinite) || bar.close <= 0 || bar.open <= 0 ||
                bar.low > Math.min(bar.open, bar.close) || bar.high < Math.max(bar.open, bar.close) ||
                bar.volume < 0 || bar.time > Date.now() / 1000 + 30) return
            revision += 1
            publish({ candles: upsertBar(state.candles, bar), status: 'live', cached: false })
          } else if (message.type === 'status' && message.status === 'ready') {
            current.send(JSON.stringify({ op: 'sub', symbol: selected.symbol }))
          } else if (message.symbol === selected.symbol && message.type === 'tick') {
            revision += 1
            publish({ candles: yahooTick(state.candles, Number(message.at), Number(message.price), period, selected.asset),
                      status: 'live' })
          } else if (message.symbol === selected.symbol && message.type === 'status') {
            publish({ status: message.status === 'closed' ? 'closed' : message.status === 'unknown' ? 'unknown' : 'delayed' })
          }
          lastMessage = Date.now()
          attempts = 0
        } catch { /* Ignore malformed provider frames. */ }
      }
      current.onclose = (event) => {
        if (!usable() || socket !== current) return
        publish({ status: 'delayed' })
        if (crypto) endpoint += 1
        const schedule = () => {
          if (!usable()) return
          attempts += 1
          reconnect = window.setTimeout(openSocket, Math.min(20_000, 700 * 2 ** Math.min(attempts, 5)) + Math.random() * 450)
        }
        if (!crypto && event.code === 4401) void renewToken().then(schedule, schedule)
        else schedule()
      }
    }

    const cache = readHistory(key)
    if (cache) publish({ candles: cache.history.candles, history: cache.history, status: 'delayed', cached: true })
    else publish(state)
    void backfill().then(openSocket)
    pulse = window.setInterval(() => {
      if (usable() && !crypto && socket?.readyState === WebSocket.OPEN) socket.send('{"op":"ping"}')
    }, 15_000)
    watchdog = window.setInterval(() => {
      if (!usable() || !socket || socket.readyState >= WebSocket.CLOSING) return
      if (Date.now() - lastMessage > (crypto ? 10_000 : 43_000)) socket.close()
    }, 2_000)
    const refresh = window.setInterval(() => { if (!crypto) void backfill() }, 90_000)

    return () => {
      controller.abort()
      clearTimeout(reconnect)
      clearInterval(pulse)
      clearInterval(watchdog)
      clearInterval(refresh)
      if (!crypto && socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ op: 'unsub', symbol: selected.symbol }))
      socket?.close()
    }
  }, [item, period, key, request, getToken, renewToken, cryptoStreams, retry, visible])

  return { visible, result: result?.key === key ? result : undefined }
}
