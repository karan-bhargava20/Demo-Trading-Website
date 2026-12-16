import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from './account-api'
import type { Bar, Instrument, MarketRequest } from './market-data'
import { rupees } from './onboarding'
import './learning.css'

const MarketChart = lazy(() => import('./market-chart'))
const noIndicators: [] = []
const noDrawings: [] = []
const noAnchor = () => undefined
const presets = [25_000, 100_000, 500_000, 1_000_000, 5_000_000]
const details: Record<string, string> = {
  REPLAY_HISTORY_UNAVAILABLE: 'Historical candles are temporarily unavailable for this instrument.',
  FX_UNAVAILABLE: 'No historical USD/INR rate is available for this session.',
  INVALID_TICK: 'Use a valid tick size for this instrument.',
  INSUFFICIENT_FUNDS: 'Not enough replay buying power.',
  NO_STOP_ACK_REQUIRED: 'Acknowledge the absence of a stop-loss.',
  RISK_ACK_REQUIRED: 'Acknowledge the risk above 1% of replay equity.',
  RISK_LIMIT_EXCEEDED: 'This order exceeds the 10% risk limit.',
  SHORT_NOT_ALLOWED: 'There is no replay holding to sell.',
  MIN_NOTIONAL: 'This order is smaller than the instrument minimum.',
  QTY_STEP: 'Use a valid quantity step for the instrument.',
}
const clock = (value: string) => new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short',
}).format(new Date(value))
type Session = {
  id: string; symbol: string; replay_timestamp: string; end_ts: string; speed: number; playing: boolean
  wallet: { cash_paise: number; initial_paise: number }
  positions: { product: string; quantity: string; average_price: string; margin_paise: number }[]
  orders: { id: string; body: { side: string; type: string; quantity: string }; status: string; reason: string | null;
    price: string | null; fees_paise: number | null; filled_at: string | null; fx_fallback: boolean | null }[]
}
type Replay = { session: Session; candles: Bar[] }
type Saved = Pick<Session, 'id' | 'symbol' | 'replay_timestamp'>

export default function ReplayPanel({ request, item }: { request: MarketRequest; item?: Instrument }) {
  const [replay, setReplay] = useState<Replay>()
  const [sessions, setSessions] = useState<Saved[]>([])
  const [preset, setPreset] = useState(500_000)
  const [type, setType] = useState('market')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const active = useRef(false)
  const path = replay && `/replay/sessions/${replay.session.id}`
  const current = replay?.session
  const advance = useCallback(async (sessionPath: string) => {
    const next = await request<Replay>(`${sessionPath}/advance`, { method: 'POST', body: {} })
    setReplay(previous => previous?.session.id === next.session.id ? {
      session: next.session,
      candles: [...previous.candles, ...next.candles].slice(-480),
    } : previous)
  }, [request])

  const action = useCallback(async (work: () => Promise<void>) => {
    if (active.current) return
    active.current = true
    setBusy(true)
    setMessage('')
    try { await work() } catch (error) {
      setMessage(error instanceof ApiError
        ? details[error.code] ?? `Replay request failed (${error.code}).`
        : 'Could not reach the replay service.')
    } finally {
      setBusy(false)
      active.current = false
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void request<Saved[]>('/replay/sessions', { signal: controller.signal }).then(setSessions).catch(() => undefined)
    void request('/usage/learning', { method: 'POST', body: { feature: 'replay' }, signal: controller.signal }).catch(() => undefined)
    return () => controller.abort()
  }, [request])
  useEffect(() => {
    if (!path || !current?.playing) return
    const handle = window.setInterval(() => {
      if (document.hidden || active.current) return
      void action(() => advance(path))
    }, 5000)
    return () => window.clearInterval(handle)
  }, [action, advance, current?.playing, path])

  const done = current?.replay_timestamp === current?.end_ts
  const products = current?.symbol.endsWith('USDT') ? ['crypto'] :
    current?.symbol.endsWith('=X') ? ['forex'] : ['delivery', 'intraday']
  return <section className="learning-panel" aria-label="Historical replay">
    <h2>Historical replay</h2>
    <p>Practice on recorded candles with a separate paper wallet. New orders are evaluated from the next eligible candle.</p>
    <div className="learning-actions">
      <label>Starting balance <select value={preset} onChange={event => setPreset(Number(event.target.value))} disabled={busy}>
        {presets.map(value => <option key={value} value={value}>{rupees(value * 100, 'en')}</option>)}
      </select></label>
      <button type="button" disabled={busy || !item?.tradable} onClick={() => void action(async () => {
        if (!item) return
        const started = await request<Session>('/replay/sessions', { method: 'POST',
          body: { symbol: item.symbol, preset_inr: preset, speed: 1 } })
        setSessions(previous => [started, ...previous])
        setReplay(await request<Replay>(`/replay/sessions/${started.id}/candles`))
      })}>Start {item?.symbol ?? 'replay'}</button>
      {sessions.length > 0 && <label>Saved session <select value={current?.id ?? ''} disabled={busy} onChange={event => {
        const id = event.target.value
        if (id) void action(async () => setReplay(await request<Replay>(`/replay/sessions/${id}/candles`)))
      }}>
        <option value="">Select session</option>
        {sessions.map(session => <option value={session.id} key={session.id}>{session.symbol} · {clock(session.replay_timestamp)}</option>)}
      </select></label>}
    </div>
    {message && <p role="alert">{message}</p>}
    {current && path && replay && <>
      <div className="learning-heading">
        <h3>{current.symbol} · {clock(current.replay_timestamp)} IST</h3>
        <strong>Cash {rupees(current.wallet.cash_paise, 'en')}</strong>
      </div>
      <div className="learning-actions">
        <button type="button" disabled={busy || done} onClick={() => void action(async () => {
          await request(`${path}/playback`, { method: 'PATCH', body: { speed: current.speed, playing: !current.playing } })
          setReplay(await request<Replay>(`${path}/candles`))
        })}>{current.playing ? 'Pause' : 'Play'}</button>
        <button type="button" disabled={busy || current.playing || done}
          onClick={() => void action(() => advance(path))}>Next candle</button>
        <label>Speed <select value={current.speed} disabled={busy || done} onChange={event => {
          const speed = Number(event.target.value)
          void action(async () => {
            await request(`${path}/playback`, { method: 'PATCH', body: { speed, playing: current.playing } })
            setReplay(await request<Replay>(`${path}/candles`))
          })
        }}>
          {Array.from({ length: 10 }, (_, index) => index + 1).map(value => <option key={value} value={value}>{value}×</option>)}
        </select></label>
        {done && <p role="status">End of recorded session.</p>}
      </div>
      <Suspense fallback={<p role="status">Loading replay chart…</p>}>
        <MarketChart bars={replay.candles} kind="candles" precision={current.symbol.endsWith('=X') ? 4 : 2} indicators={noIndicators}
          drawings={noDrawings} draft={null} chosen="" toolsEnabled={false} selectAnchor={noAnchor} />
      </Suspense>
      <form key={current.id} className="learning-editor" onSubmit={event => {
        event.preventDefault()
        const data = new FormData(event.currentTarget)
        const body: Record<string, unknown> = { symbol: current.symbol, product: data.get('product'),
          side: data.get('side'), quantity: data.get('quantity'), type, no_stop_ack: data.has('no_stop_ack'),
          risk_ack: data.has('risk_ack') }
        for (const field of ['limit_price', 'trigger_price', 'stop_loss', 'take_profit']) {
          const value = data.get(field)
          if (value) body[field] = value
        }
        void action(async () => {
          await request(`${path}/orders`, { method: 'POST', body, idempotencyKey: crypto.randomUUID() })
          setReplay(await request<Replay>(`${path}/candles`))
        })
      }}>
        <fieldset disabled={busy || done}>
          <legend>Replay order</legend>
          <div className="learning-actions">
            <label>Side <select name="side"><option value="buy">Buy</option><option value="sell">Sell</option></select></label>
            <label>Product <select name="product">{products.map(value => <option key={value}>{value}</option>)}</select></label>
            <label>Type <select value={type} onChange={event => setType(event.target.value)}>
              <option value="market">Market</option><option value="limit">Limit</option>
              <option value="sl_m">Stop market</option><option value="sl">Stop limit</option><option value="tp">Take profit</option>
            </select></label>
            <label>Quantity <input name="quantity" type="text" inputMode="decimal" required /></label>
            {['limit', 'sl', 'tp'].includes(type) && <label>Limit <input name="limit_price" inputMode="decimal" required /></label>}
            {['sl_m', 'sl'].includes(type) && <label>Trigger <input name="trigger_price" inputMode="decimal" required /></label>}
            <label>Protective stop <input name="stop_loss" inputMode="decimal" /></label>
            <label>Bracket target <input name="take_profit" inputMode="decimal" /></label>
          </div>
          <div className="learning-choices">
            <label><input name="no_stop_ack" type="checkbox" />I understand this order may have no protective stop</label>
            <label><input name="risk_ack" type="checkbox" />I acknowledge risk above 1% of replay equity</label>
          </div>
          <button type="submit">Queue replay order</button>
        </fieldset>
      </form>
      {current.positions.length > 0 && <section><h3>Replay positions</h3><ul>{current.positions.map(position =>
        <li key={position.product}>{position.product} · {position.quantity} at {position.average_price} ·
          Margin {rupees(position.margin_paise, 'en')}</li>)}</ul></section>}
      <section><h3>Replay orders</h3>
        {current.orders.length ? <ul className="learning-list">{current.orders.map(order => <li key={order.id} className="learning-card">
          <p>{order.body.side} {order.body.quantity} · {order.body.type} · {order.status}</p>
          {order.price !== null && <p>Fill {order.price} · Fees {rupees(order.fees_paise ?? 0, 'en')}
            {order.fx_fallback && ' · Prior USD/INR close used'}</p>}
          {order.reason && <p>{details[order.reason] ?? order.reason}</p>}
          {order.status === 'pending' && <button type="button" disabled={busy} onClick={() => void action(async () => {
            await request(`${path}/orders/${order.id}`, { method: 'DELETE' })
            setReplay(await request<Replay>(`${path}/candles`))
          })}>Cancel replay order</button>}
        </li>)}</ul> : <p>No replay orders yet.</p>}
      </section>
    </>}
  </section>
}
