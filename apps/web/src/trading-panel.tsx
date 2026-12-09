import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError } from './account-api'
import { rewardRisk } from './market-drawings'
import { apiSocketURL, type Instrument, type MarketRequest } from './market-data'
import './trading-panel.css'

type Product = 'delivery' | 'intraday' | 'forex' | 'crypto'
type OrderType = 'market' | 'limit' | 'sl' | 'sl_m' | 'tp'
type OrderBody = {
  symbol: string; product: Product; type: OrderType; side: 'buy' | 'sell'; quantity: string;
  limit_price?: string; trigger_price?: string; stop_loss?: string; take_profit?: string;
  validity: 'DAY' | 'GTC'; risk_ack?: boolean; no_stop_ack?: boolean
}
type Fee = { name: string; paise: number; provenance: 'official' | 'simulated' }
type Preview = {
  price: string; turnover_paise: number; fees: Fee[]; reserved_paise: number; risk_pct: string | null;
  requires_stop_ack: boolean; concentration_warning: boolean; quote_per_units: number; fx_at: string | null;
  spread_bps: string; slippage_bps: string; suggested_quantity?: string | null; risk_entry_price?: string
}
type Fill = { price: string; fees_paise: number; filled_at: string; catch_up: boolean; fees: Fee[] }
type Order = { id: string; symbol: string; product: Product; status: string; reason: string | null; order: OrderBody; fill: Fill | null }
type Position = {
  symbol: string; product: Product; quantity: string; average_price: string; unrealized_paise: number; mark_price: string | null
}
type Portfolio = {
  equity_paise: number; cash_paise: number; margin_used_paise: number; reserved_paise: number; available_paise: number;
  day_pnl_paise: number | null; realized_paise: number; positions: Position[]; reset_presets: number[]; marks_complete?: boolean
}
type Trade = {
  id: string; symbol: string; side: string; closed_at: string | null; realized_paise: number;
  price_effect_paise: number; fx_effect_paise: number; entry_fees_paise: number; exit_fees_paise: number
}
type Notice = { id: string; read_at: string | null; created_at: string; type: string; payload: { symbol?: string; reason?: string } }
type Tab = 'portfolio' | 'orders' | 'trades' | 'notifications'
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })
const inr = (paise: number) => money.format(paise / 100)
const ist = (date: string) => new Date(date).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })
const types: Record<OrderType, string> = { market: 'Market', limit: 'Limit', sl: 'Stop-loss limit', sl_m: 'Stop-loss market', tp: 'Take-profit' }
const messages: Record<string, string> = {
  MARKET_CLOSED: 'The market is closed.', STALE_FEED: 'The price feed is delayed. Trading is paused.',
  PRICE_UNAVAILABLE: 'A fresh server price is unavailable.', FX_UNAVAILABLE: 'The server could not get a recent USD/INR conversion rate.',
  CATCH_UP_PENDING: 'The server is checking pending orders after a gap. Try again shortly.',
  ORDER_ALREADY_FILLED: 'The order has already filled.', INSUFFICIENT_FUNDS: 'Available funds are too low for this order.',
  QTY_STEP: 'Use a quantity that matches the lot or step size.', INVALID_TICK: 'Use prices that match the tick size.',
  INVALID_TRIGGER: 'Check the direction of the stop or target.', SHORT_NOT_ALLOWED: 'You cannot sell more than you hold for this product.',
  RISK_LIMIT_EXCEEDED: 'This trade exceeds the 10% risk cap.', RESET_COOLDOWN: 'You can reset the wallet once every 24 hours.',
  RISK_SIZE_UNAVAILABLE: 'No valid lot fits the 1% risk limit and available funds with this stop.',
  DAILY_LOSS_LOCK: 'New margin trades are paused until tomorrow.', PRICE_BAND: 'This order price is too far from the current market.',
  LIMIT_EXCEEDED: 'The account has reached a position or order limit.', MIN_NOTIONAL: 'The order is below the exchange minimum.',
  RISK_ACK_REQUIRED: 'Acknowledge the estimated risk before placing this order.',
  NO_STOP_ACK_REQUIRED: 'Acknowledge that this order has no protective stop.',
}

function errorText(error: unknown) {
  return error instanceof ApiError ? messages[error.code] ?? `Request failed (${error.code}).` : 'The request failed. Try again.'
}

function Ticket({ item, products, request, closed, editing, done }: {
  item: Instrument; products: Product[]; request: MarketRequest; closed: boolean; editing?: Order;
  done: (message: string) => void
}) {
  const [product, setProduct] = useState<Product>(editing?.order.product ?? products[0])
  const [side, setSide] = useState<OrderBody['side']>(editing?.order.side ?? 'buy')
  const [type, setType] = useState<OrderType>(editing?.order.type ?? 'market')
  const [result, setResult] = useState<{ body: OrderBody; costs: Preview }>()
  const [ack, setAck] = useState(false)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [quantity, setQuantity] = useState(editing?.order.quantity ?? item.lot ?? '')
  const [stop, setStop] = useState(editing?.order.stop_loss ?? '')
  const [sizingSet, setSizingSet] = useState(false)
  const [validity, setValidity] = useState<OrderBody['validity']>(editing?.order.validity ?? (item.asset === 'crypto' ? 'GTC' : 'DAY'))
  const nextKey = useRef('')
  const prices = item.quote_per_units === 100 ? 'INR per 100 JPY' : item.currency

  async function estimate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const input = new FormData(event.currentTarget)
    const body: OrderBody = { symbol: item.symbol, product, side, type, quantity: String(input.get('quantity') ?? ''),
      validity: product === 'intraday' || product === 'forex' ? 'DAY' : validity }
    for (const field of ['limit_price', 'trigger_price', 'stop_loss', 'take_profit'] as const) {
      const value = input.get(field)
      if (typeof value === 'string' && value) body[field] = value
    }
    setBusy(true)
    setStatus('')
    try {
      const path = editing ? `/orders/${editing.id}/preview` : '/orders/preview'
      const autoSize = !editing && !sizingSet && !!body.stop_loss
      const { quantity: _quantity, ...terms } = body
      const costs = await request<Preview>(autoSize ? '/orders/size' : path, { method: 'POST', body: autoSize ? terms : body })
      if (autoSize && costs.suggested_quantity) {
        body.quantity = costs.suggested_quantity
        setQuantity(body.quantity)
      }
      nextKey.current = crypto.randomUUID()
      setAck(false)
      setResult({ body, costs })
    } catch (error) { setStatus(errorText(error)) }
    finally { setBusy(false) }
  }

  async function submit() {
    if (!result) return
    setBusy(true)
    setStatus('')
    try {
      const body = { ...result.body, risk_ack: ack && !result.costs.requires_stop_ack, no_stop_ack: ack && result.costs.requires_stop_ack }
      const order = await request<Order>(editing ? `/orders/${editing.id}` : '/orders',
        { method: editing ? 'PATCH' : 'POST', body, idempotencyKey: nextKey.current })
      setResult(undefined)
      done(order.fill ? `Filled at ${formatPrice(order.fill.price)} ${prices}.` : `Order ${order.status.replaceAll('_', ' ')}.`)
    } catch (error) { setStatus(errorText(error)) }
    finally { setBusy(false) }
  }

  function formatPrice(value: string) { return item.asset === 'forex' ? Number(value).toFixed(4) : value }
  const needsAck = result && (result.costs.requires_stop_ack || Number(result.costs.risk_pct) > 1)
  const ratio = result && rewardRisk(Number(result.costs.risk_entry_price ?? result.costs.price),
    Number(result.body.stop_loss), Number(result.body.take_profit))
  function priceInput(name: 'limit_price' | 'trigger_price' | 'stop_loss' | 'take_profit', label: string, required = false) {
    return <label>{label} ({prices}){name === 'stop_loss'
      ? <input type="number" name={name} step="any" min="0.0000000001" value={stop}
        onChange={event => setStop(event.target.value)} />
      : <input type="number" name={name} step="any" min="0.0000000001" required={required}
        defaultValue={editing?.order[name]} />}</label>
  }
  return <div className="trading-ticket">
    <h3>{editing ? 'Replace pending order' : 'Order ticket'}</h3>
    <details><summary>Order terms · ऑर्डर की जानकारी</summary>
      <p>A stop sets the protective exit. A target sets the intended profit level.</p>
      <p lang="hi">स्टॉप सुरक्षा के लिए निकास स्तर है। लक्ष्य लाभ लेने का स्तर है।</p>
      <a href="/glossary.html">Trading glossary · ट्रेडिंग शब्दावली</a>
    </details>
    <form onSubmit={estimate} onChange={() => { setResult(undefined); setStatus('') }}>
      <fieldset disabled={busy || closed}>
        <label>Product<select value={product} onChange={event => setProduct(event.target.value as Product)}>
          {products.map(value => <option key={value} value={value}>{value}</option>)}
        </select></label>
        <label>Side<select value={side} onChange={event => setSide(event.target.value as OrderBody['side'])}>
          <option value="buy">Buy{product === 'intraday' || product === 'forex' ? ' / cover' : ''}</option>
          <option value="sell">Sell{product === 'intraday' || product === 'forex' ? ' / short' : ''}</option>
        </select></label>
        <label>Order type<select value={type} onChange={event => setType(event.target.value as OrderType)}>
          {Object.entries(types).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
        </select></label>
        <label>Quantity{item.lot && Number(item.lot) > 1 ? ` (lot ${Number(item.lot).toLocaleString('en-IN')})` : ''}
          <input name="quantity" type="number" min={item.lot ?? '0.0000000001'} step={item.lot ?? 'any'}
            required={!!editing || sizingSet || !stop || type === 'tp'}
            value={quantity} onChange={event => { setQuantity(event.target.value); setSizingSet(true) }} /></label>
        {['limit', 'sl', 'tp'].includes(type) && priceInput('limit_price', type === 'tp' ? 'Target' : 'Limit price', true)}
        {['sl', 'sl_m'].includes(type) && priceInput('trigger_price', 'Trigger price', true)}
        {type !== 'tp' && priceInput('stop_loss', 'Protective stop')}
        {type !== 'tp' && priceInput('take_profit', 'Bracket target')}
        {['crypto', 'delivery'].includes(product) && <label>Validity<select value={validity}
          onChange={event => setValidity(event.target.value as OrderBody['validity'])}><option>DAY</option><option>GTC</option></select></label>}
        <button type="submit">Preview costs</button>
      </fieldset>
    </form>
    {closed && <p>Market closed. Orders can be entered during trading hours.</p>}
    {side === 'sell' && ['intraday', 'forex'].includes(product) && <p>Short positions can lose more than your margin.</p>}
    {result && <section aria-label="Estimated order costs">
      <p>Indicative price {formatPrice(result.costs.price)} {prices} · Turnover {inr(result.costs.turnover_paise)} · Reserve {inr(result.costs.reserved_paise)}</p>
      <p>Spread {result.costs.spread_bps} bps · Slippage {result.costs.slippage_bps} bps (simulated)</p>
      {ratio && <figure className="ticket-ratio">
        <figcaption>Risk to reward 1:{ratio.ratio.toFixed(2)}</figcaption>
        <label>Risk <progress className="ticket-risk" value={ratio.risk} max={Math.max(ratio.risk, ratio.reward)} /></label>
        <label>Reward <progress className="ticket-reward" value={ratio.reward} max={Math.max(ratio.risk, ratio.reward)} /></label>
      </figure>}
      <details><summary>Estimated fees {inr(result.costs.fees.reduce((total, fee) => total + fee.paise, 0))}</summary>
        <ul>{result.costs.fees.map(fee => <li key={fee.name}>{fee.name} · {inr(fee.paise)} · {fee.provenance}</li>)}</ul>
      </details>
      {result.costs.fx_at && <p>USD/INR rate is from {ist(result.costs.fx_at)} IST.</p>}
      {result.costs.concentration_warning && <p>This order represents more than 25% of your equity.</p>}
      {needsAck && <label className="trading-ack"><input type="checkbox" checked={ack} onChange={event => setAck(event.target.checked)} />
        {result.costs.requires_stop_ack ? 'I understand this order has no protective stop.'
          : `I understand this trade risks ${Number(result.costs.risk_pct).toFixed(2)}% of my equity.`}</label>}
      {Number(result.costs.risk_pct) > 10 && <p>{messages.RISK_LIMIT_EXCEEDED}</p>}
      <button type="button" disabled={busy || closed || Number(result.costs.risk_pct) > 10 || Boolean(needsAck && !ack)}
        onClick={() => void submit()}>
        {editing ? 'Confirm replacement' : 'Place paper order'}
      </button>
    </section>}
    <p role="status">{status}</p>
  </div>
}

export default function TradingPanel({ item, advanced, minor, request, closed, getToken, renewToken, visible, selectSymbol }: {
  item: Instrument; advanced: boolean; minor: boolean; request: MarketRequest; closed: boolean; visible: boolean;
  getToken: () => string | undefined; renewToken: () => Promise<string>; selectSymbol: (value: string) => void
}) {
  const [tab, setTab] = useState<Tab>('portfolio')
  const [portfolio, setPortfolio] = useState<Portfolio>()
  const [orders, setOrders] = useState<Order[]>([])
  const [trades, setTrades] = useState<Trade[]>([])
  const [notices, setNotices] = useState<Notice[]>([])
  const [editing, setEditing] = useState<Order>()
  const [status, setStatus] = useState('')
  const [failure, setFailure] = useState('')
  const [revision, setRevision] = useState(0)
  const [reset, setReset] = useState(false)
  const [working, setWorking] = useState(false)
  const update = () => setRevision(value => value + 1)
  const products: Product[] = item.asset === 'forex' ? advanced ? ['forex'] : []
    : item.asset === 'crypto' ? minor ? [] : ['crypto'] : advanced ? ['delivery', 'intraday'] : ['delivery']

  useEffect(() => {
    if (!visible) return
    const controller = new AbortController()
    const options = { signal: controller.signal }
    async function refresh() {
      try {
        const notifications = request<Notice[]>('/notifications', options).then(data => { if (!options.signal.aborted) setNotices(data) })
        const data = tab === 'portfolio' ? request<Portfolio>('/portfolio', options).then(value => { if (!options.signal.aborted) setPortfolio(value) })
          : tab === 'orders' ? request<Order[]>('/orders', options).then(value => { if (!options.signal.aborted) setOrders(value) })
            : tab === 'trades' ? request<Trade[]>('/trades', options).then(value => { if (!options.signal.aborted) setTrades(value) }) : undefined
        await Promise.all([notifications, data])
        if (!options.signal.aborted) setFailure('')
      } catch (error) { if (!options.signal.aborted) setFailure(errorText(error)) }
    }
    void refresh()
    const timer = window.setInterval(() => void refresh(), 15_000)
    return () => { controller.abort(); clearInterval(timer) }
  }, [request, tab, revision, visible])

  useEffect(() => {
    if (!visible || !getToken()) return
    const socket = new WebSocket(apiSocketURL())
    socket.onopen = () => socket.send(JSON.stringify({ op: 'auth', token: getToken() }))
    socket.onmessage = ({ data }) => {
      try { if (JSON.parse(String(data)).type === 'order') setRevision(value => value + 1) } catch { /* Ignore malformed frames. */ }
    }
    socket.onclose = event => {
      if (event.code === 4401) void renewToken().catch(() => undefined)
    }
    const timer = window.setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send('{"op":"ping"}')
    }, 15_000)
    return () => { clearInterval(timer); socket.onclose = null; socket.close() }
  }, [getToken, renewToken, visible])

  async function action(path: string, success: string, body?: object, method = 'POST') {
    setWorking(true)
    setStatus('')
    try {
      await request(path, { method, body })
      setStatus(success); update()
    } catch (error) { setStatus(errorText(error)) }
    finally { setWorking(false) }
  }

  return <section className="trading-panel" aria-label="Trading and portfolio">
    {item.tradable && products.length > 0 ? <Ticket key={`${item.symbol}:${advanced}:${editing?.id ?? ''}`}
      item={item} request={request} closed={closed} products={products} editing={editing?.symbol === item.symbol ? editing : undefined}
      done={message => { setEditing(undefined); setStatus(message); setTab('orders'); update() }} />
      : <p>{item.tradable ? 'Switch to Advanced mode to trade INR forex.' : 'This instrument is view only.'}</p>}
    {editing && <button type="button" onClick={() => setEditing(undefined)}>Discard replacement</button>}
    <nav aria-label="Trading records">
      {(['portfolio', 'orders', 'trades', 'notifications'] as const).map(value => <button type="button" key={value}
        aria-pressed={tab === value} onClick={() => { setTab(value); setReset(false) }}>
        {value}{value === 'notifications' && notices.some(note => !note.read_at) ? ` (${notices.filter(note => !note.read_at).length})` : ''}
      </button>)}
    </nav>
    <p role="status">{status || failure}</p>
    {tab === 'portfolio' && portfolio && <>
      <dl className="trading-balances">
        {([['Equity', portfolio.equity_paise], ['Cash', portfolio.cash_paise], ['Available', portfolio.available_paise],
          ['Margin used', portfolio.margin_used_paise], ['Reserved', portfolio.reserved_paise],
          ['Day P&L', portfolio.day_pnl_paise], ['Realized P&L', portfolio.realized_paise]] as const).map(([label, value]) =>
          <div key={label}><dt>{label}</dt><dd>{value === null ? 'Unavailable' : inr(value)}</dd></div>)}
      </dl>
      {portfolio.marks_complete === false && <p>Equity uses cost basis for positions with unavailable live marks.</p>}
      <ul>{portfolio.positions.map(position => <li key={`${position.symbol}:${position.product}`}>
        {position.symbol} · {position.product} · {position.quantity} units · {position.mark_price === null
          ? 'Live mark unavailable' : `Unrealized ${inr(position.unrealized_paise)}`}
      </li>)}</ul>
      {!portfolio.positions.length && <p>No open positions.</p>}
      <button type="button" onClick={() => setReset(value => !value)} aria-expanded={reset}>Reset paper wallet</button>
      {reset && <form onSubmit={event => {
        event.preventDefault()
        const preset = Number(new FormData(event.currentTarget).get('preset'))
        void action('/wallet/reset', 'Paper wallet reset.', { preset_inr: preset, confirm: true })
      }} className="trading-reset">
        <p>Reset closes open positions and cancels pending orders. Your old trades stay in the journal.</p>
        <label>New virtual balance<select name="preset">{portfolio.reset_presets.map(value =>
          <option value={value} key={value}>{inr(value * 100)}</option>)}</select></label>
        <label className="trading-ack"><input type="checkbox" required />I want to archive this wallet.</label>
        <button type="submit" disabled={working}>Confirm reset</button>
      </form>}
    </>}
    {tab === 'orders' && <ul className="trading-records">{orders.map(order => <li key={order.id}>
      <strong>{order.symbol} · {order.order.side} {order.order.quantity}</strong>
      <span>{types[order.order.type]} · {order.status.replaceAll('_', ' ')}{order.reason ? ` · ${messages[order.reason] ?? order.reason}` : ''}</span>
      {order.status === 'pending' && <div><button type="button" disabled={working}
        onClick={() => void action(`/orders/${order.id}`, 'Order cancelled.', undefined, 'DELETE')}>Cancel</button>
        <button type="button" onClick={() => { selectSymbol(order.symbol); setEditing(order) }}>Modify</button></div>}
      {order.fill && <details><summary>{order.fill.catch_up ? 'Filled while the server was away' : 'Fill details'} · {ist(order.fill.filled_at)} IST</summary>
        <p>Price {order.fill.price} · Fees {inr(order.fill.fees_paise)}</p>
        <ul>{order.fill.fees.map(fee => <li key={fee.name}>{fee.name} · {inr(fee.paise)} · {fee.provenance}</li>)}</ul>
      </details>}
    </li>)}</ul>}
    {tab === 'trades' && <ul className="trading-records">{trades.map(trade => <li key={trade.id}>
      <strong>{trade.symbol} · {trade.side === 'buy' ? 'Long' : 'Short'} · {trade.closed_at ? 'Closed' : 'Open'}</strong>
      <span>Realized {inr(trade.realized_paise)} · Price {inr(trade.price_effect_paise)} · FX {inr(trade.fx_effect_paise)}
        {' '}· Fees {inr(trade.entry_fees_paise + trade.exit_fees_paise)}</span>
    </li>)}</ul>}
    {tab === 'notifications' && <ul className="trading-records">{notices.map(note => <li key={note.id}>
      <strong>{note.type === 'account_inactive' ? 'Inactivity notice' : note.type.replaceAll('_', ' ')} {note.payload.symbol}</strong>
      {note.type === 'account_inactive' && <span>Accounts inactive for 18 months enter the 30-day deletion period.</span>}
      <span>{ist(note.created_at)} IST</span>
      {!note.read_at && <button type="button" disabled={working}
        onClick={() => void action(`/notifications/${note.id}/read`, 'Notification read.')}>Mark read</button>}
    </li>)}</ul>}
    {((tab === 'orders' && !orders.length) || (tab === 'trades' && !trades.length) ||
      (tab === 'notifications' && !notices.length)) && <p>No {tab} yet.</p>}
  </section>
}
