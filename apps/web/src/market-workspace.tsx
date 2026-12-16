import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import type { Account, Mode } from './account-api'
import type { AgentAction, AgentSettings } from './agent-panel'
import { periods, type Asset, type Catalogue, type Instrument, type MarketRequest, type Period } from './market-data'
import type { Anchor, Drawing, DrawingTool } from './market-drawings'
import type { ChartType } from './market-chart'
import { advancedChartTypes, boxCharts } from './advanced-chart-types'
import { advancedDrawingTools, fibDefaults } from './advanced-drawing-tools'
import { indicatorOptions, type Indicator } from './market-indicators'
import { useMarketData } from './use-market-data'
import './market-workspace.css'

const MarketChart = lazy(() => import('./market-chart'))
const TradingPanel = lazy(() => import('./trading-panel'))
const TradeJournal = lazy(() => import('./trade-journal'))
const TradeAnalytics = lazy(() => import('./trade-analytics'))
const ReplayPanel = lazy(() => import('./replay-panel'))
const AgentPanel = lazy(() => import('./agent-panel'))
const emptyStreams: string[] = []
const emptyBars: [] = []
const basicTools: readonly { value: DrawingTool; label: string; points: number }[] = [
  { value: 'trend', label: 'Trend Line', points: 2 },
  { value: 'horizontal', label: 'Horizontal Line', points: 1 },
  { value: 'vertical', label: 'Vertical Line', points: 1 },
  { value: 'rr', label: 'R:R overlay', points: 3 },
]
const tools = [...basicTools, ...advancedDrawingTools]
const groups: { value: Asset | 'all' | 'favourites'; label: string }[] = [
  { value: 'all', label: 'All instruments' }, { value: 'favourites', label: 'Favourites' },
  { value: 'equity', label: 'NSE stocks' }, { value: 'etf', label: 'ETFs' }, { value: 'index', label: 'Indices' },
  { value: 'forex', label: 'INR forex' }, { value: 'crypto', label: 'Crypto' },
]
type Event = 'chart_type_changed' | 'indicator_added' | 'drawing_used' | 'timeframe_changed'
type DrawingState = { current: Drawing[]; undo: Drawing[][] }
const emptyDrawing: DrawingState = { current: [], undo: [] }

function favouritesFor(account: string): string[] {
  try {
    const items: unknown = JSON.parse(localStorage.getItem(`rfd-favourites-v1:${account}`) ?? '[]')
    return Array.isArray(items) ? items.filter((item): item is string => typeof item === 'string').slice(0, 125) : []
  } catch { return [] }
}

function instrumentName(item: Instrument) { return item.asset === 'equity' ? item.symbol.replace(/\.NS$/, '') : item.name }

function InstrumentList({ instruments, selected, marked, onSelect, toggle }: {
  instruments: Instrument[]; selected?: string; marked: string[];
  onSelect: (symbol: string) => void; toggle: (symbol: string) => void;
}) {
  const [group, setGroup] = useState<Asset | 'all' | 'favourites'>('all')
  const [search, setSearch] = useState('')
  const query = search.trim().toUpperCase()
  const filtered = instruments.filter(item =>
    (group === 'all' || (group === 'favourites' ? marked.includes(item.symbol) : item.asset === group)) &&
    `${item.name} ${item.symbol}`.toUpperCase().includes(query),
  )

  return <>
    <label>Search instruments<input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Symbol or name" /></label>
    <label>Category<select value={group} onChange={event => setGroup(event.target.value as typeof group)}>
      {groups.map(item => <option key={item.value} value={item.value}>{item.label}</option>)}
    </select></label>
    <ul className="market-symbols" aria-label="Instruments">
      {filtered.map(item => <li key={item.symbol}>
        <button className="market-symbol" type="button" aria-current={selected === item.symbol ? 'true' : undefined}
          onClick={() => onSelect(item.symbol)}>
          <strong>{instrumentName(item)}</strong>
          <span>{!item.tradable ? 'View only' : item.symbol}</span>
        </button>
        <button className="market-star" type="button" aria-pressed={marked.includes(item.symbol)}
          aria-label={`Favourite ${instrumentName(item)}`} onClick={() => toggle(item.symbol)}>
          {marked.includes(item.symbol) ? '★' : '☆'}
        </button>
      </li>)}
    </ul>
    {!filtered.length && <p className="market-note">No matching instruments.</p>}
  </>
}

export default function MarketWorkspace({ user, request, getToken, renewToken, setMode }: {
  user: Account; request: MarketRequest; getToken: () => string | undefined;
  renewToken: () => Promise<string>; setMode: (mode: Mode) => void;
}) {
  const [catalogue, setCatalogue] = useState<Catalogue>()
  const [catalogueError, setCatalogueError] = useState(false)
  const [catalogueRetry, setCatalogueRetry] = useState(0)
  const [symbol, setSymbol] = useState('RELIANCE.NS')
  const [period, setPeriod] = useState<Period>('5m')
  const [kind, setKind] = useState<ChartType>('candles')
  const [chartPack, setChartPack] = useState(false)
  const [boxSize, setBoxSize] = useState('')
  const [indicators, setIndicators] = useState<Indicator[]>([])
  const [studySearch, setStudySearch] = useState('')
  const [showStudies, setShowStudies] = useState(false)
  const [favourites, setFavourites] = useState(() => favouritesFor(user.user_id))
  const [retry, setRetry] = useState(0)
  const [drawings, setDrawings] = useState<Record<string, DrawingState>>({})
  const [tool, setTool] = useState<DrawingTool>()
  const [anchors, setAnchors] = useState<Anchor[]>([])
  const [drawError, setDrawError] = useState('')
  const [fibInput, setFibInput] = useState(fibDefaults.join(', '))
  const [chosen, setChosen] = useState('')
  const [priceEntry, setPriceEntry] = useState('')
  const [anchorTime, setAnchorTime] = useState('')
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawingOpen, setDrawingOpen] = useState(() => !matchMedia('(max-width: 760px)').matches)
  const [tradingOpen, setTradingOpen] = useState(false)
  const [learning, setLearning] = useState<'journal' | 'analytics' | 'replay'>()
  const [agent, setAgent] = useState<AgentSettings>()
  const [agentOpen, setAgentOpen] = useState(false)
  const snapshot = useRef<() => string | undefined>()
  const drawer = useRef<HTMLDialogElement>(null)
  const instruments = catalogue?.instruments ?? []
  const item = instruments.find(candidate => candidate.symbol === symbol)
  const { visible, result } = useMarketData(item, period, request, getToken, renewToken, catalogue?.crypto_streams ?? emptyStreams, retry)
  const bars = result?.candles ?? emptyBars
  const advance = user.ui_mode === 'advanced' && !user.is_minor
  const packEnabled = advance && chartPack
  const activeKind = !packEnabled && kind !== 'candles' && kind !== 'line' ? 'candles' : kind
  const saved = drawings[symbol] ?? emptyDrawing
  const activeTool = tools.find(candidate => candidate.value === tool)
  const draft = advance && activeTool && anchors.length ? { id: 'draft', tool: activeTool.value, points: anchors } : null
  const last = bars.at(-1)
  const precision = item?.asset === 'forex' ? 4 : item?.asset === 'crypto' && last && last.close < 1 ? 6 : 2
  const selectedDrawing = saved.current.find(drawing => drawing.id === chosen)
  const isFib = (value?: DrawingTool) => value === 'fib_retrace' || value === 'fib_extend'
  const readFib = () => {
    const ratios = fibInput.split(',').map(value => value.trim() === '' ? NaN : Number(value))
    return ratios.length <= 16 && ratios.every(value => Number.isFinite(value) && value >= -10 && value <= 10)
      ? Array.from(new Set(ratios)).sort((a, b) => a - b) : undefined
  }

  useEffect(() => {
    const controller = new AbortController()
    setCatalogueError(false)
    void request<Catalogue>('/instruments', { signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setCatalogue(value)
    }).catch(() => {
      if (!controller.signal.aborted) setCatalogueError(true)
    })
    return () => controller.abort()
  }, [request, catalogueRetry])

  useEffect(() => {
    const controller = new AbortController()
    void request<AgentSettings>('/agent/config', { signal: controller.signal }).then(result => {
      if (!controller.signal.aborted) setAgent(result)
    }).catch(() => {})
    return () => controller.abort()
  }, [request])

  function agentAction(action: AgentAction) {
    const { name, symbol: nextSymbol, timeframe, chart_type: chartType, indicator } = action
    if (name === 'set_symbol' && nextSymbol && instruments.some(candidate => candidate.symbol === nextSymbol)) {
      selectSymbol(nextSymbol)
      return nextSymbol
    }
    const period = periods.find(value => value === timeframe)
    if (name === 'set_timeframe' && period) {
      setPeriod(period)
      return `Timeframe ${period}`
    }
    if (name === 'set_chart_type' && chartType === 'candles') {
      setKind(chartType)
      return 'Candlestick chart'
    }
    if (name === 'set_chart_type' && chartType === 'line') {
      setKind(chartType)
      return 'Line chart'
    }
    if (name === 'set_chart_type' && packEnabled && chartType && Object.hasOwn(advancedChartTypes, chartType)) {
      setKind(chartType as ChartType)
      return advancedChartTypes[chartType as keyof typeof advancedChartTypes]
    }
    const study = indicatorOptions.find(value => value === indicator)
    if (study && name === 'add_indicator') {
      setIndicators(current => [...new Set([...current, study])])
      return `Added ${study}`
    }
    if (study && name === 'remove_indicator') {
      setIndicators(current => current.filter(value => value !== study))
      return `Removed ${study}`
    }
  }

  useEffect(() => {
    if (drawerOpen && !drawer.current?.open) drawer.current?.showModal()
    if (!drawerOpen && drawer.current?.open) drawer.current.close()
  }, [drawerOpen])

  function log(event: Event, value: string) {
    void request<void>('/usage/chart', { method: 'POST', body: { event, value } }).catch(() => undefined)
  }

  function mark(value: string) {
    const next = favourites.includes(value) ? favourites.filter(item => item !== value) : [...favourites, value]
    setFavourites(next)
    try { localStorage.setItem(`rfd-favourites-v1:${user.user_id}`, JSON.stringify(next)) } catch { /* optional */ }
  }

  function selectSymbol(value: string) {
    setSymbol(value)
    setDrawerOpen(false)
    setTool(undefined)
    setAnchors([])
    setAnchorTime('')
    setChosen('')
    setBoxSize('')
    setDrawError('')
  }

  function revise(next: Drawing[]) {
    setDrawings(previous => {
      const before = previous[symbol] ?? emptyDrawing
      return { ...previous, [symbol]: { current: next, undo: [...before.undo.slice(-29), before.current] } }
    })
  }

  function undo() {
    if (!saved.undo.length) return
    setDrawings(previous => ({ ...previous, [symbol]: { current: saved.undo.at(-1)!, undo: saved.undo.slice(0, -1) } }))
    setChosen('')
  }

  function place(point: Anchor) {
    if (!activeTool || !advance || saved.current.length >= 60) return
    setDrawError('')
    const points = [...anchors, point]
    if (!activeTool.points || points.length < activeTool.points) {
      if (points.length > 200) return
      setAnchors(points)
      return
    }
    finishDrawing(points)
  }

  function finishDrawing(points: Anchor[]) {
    if (!activeTool) return
    if (activeTool.value === 'rr' && (points[1].price - points[0].price) * (points[2].price - points[0].price) >= 0) {
      setDrawError('Stop and target must be on opposite sides of entry.')
      setAnchors([])
      return
    }
    const id = crypto.randomUUID()
    const levels = isFib(activeTool.value) ? readFib() : undefined
    if (isFib(activeTool.value) && !levels) {
      setDrawError('Enter up to 16 comma-separated Fibonacci levels from −10 to 10.')
      return
    }
    revise([...saved.current, { id, tool: activeTool.value, points, levels }])
    setChosen(id)
    setTool(undefined)
    setAnchors([])
    log('drawing_used', activeTool.value)
  }

  const listProps = { instruments, selected: symbol, marked: favourites, onSelect: selectSymbol, toggle: mark }
  const hours = item ? catalogue?.sessions[item.asset] : undefined
  const closed = result?.status === 'closed' || (result?.status !== 'live' && hours?.status === 'closed')
  const status = result?.status === 'unavailable' ? 'Data unavailable'
    : closed ? 'Market closed' : result?.status === 'live' ? 'Updating'
      : result?.status === 'unknown' ? 'Market hours unavailable' : 'Waiting for updates'

  if (catalogueError) return <section className="market-panel market-wait" aria-label="Markets">
    <p role="status">Couldn’t load the instrument list.</p>
    <button type="button" onClick={() => setCatalogueRetry(value => value + 1)}>Retry markets</button>
  </section>

  if (!catalogue) return <div className="market-skeleton" role="status">Loading markets…</div>

  return <section className="market-workspace" aria-label="Market workspace">
    <aside className="market-panel market-sidebar" aria-label="Watchlist">
      <h2>Watchlist</h2>
      <InstrumentList {...listProps} />
    </aside>
    <dialog ref={drawer} className="market-drawer" onClose={() => setDrawerOpen(false)} aria-labelledby="market-drawer-title">
      <header><h2 id="market-drawer-title">Watchlist</h2><button type="button" onClick={() => setDrawerOpen(false)}>Close</button></header>
      <InstrumentList {...listProps} />
    </dialog>
    <section className="market-panel market-chart-panel" aria-label="Market chart controls">
      <header className="market-heading">
        <div>
          <button type="button" className="market-open-drawer" onClick={() => setDrawerOpen(true)}>Watchlist</button>
          <h2>{item ? instrumentName(item) : symbol}</h2>
          <div className="market-meta"><span>{item?.symbol}</span><span>{status}</span>{item && !item.tradable && <span>View only</span>}</div>
        </div>
        <div className="market-quote">
          <strong>{last ? new Intl.NumberFormat('en-IN', { minimumFractionDigits: precision, maximumFractionDigits: precision }).format(last.close) : '—'}</strong>
          <span>{item?.currency} · Delayed / indicative</span>
        </div>
      </header>
      <div className="market-controls">
        <label><span>Timeframe</span><select value={period} onChange={event => {
          const next = event.target.value as Period
          setPeriod(next); setAnchors([]); setAnchorTime(''); log('timeframe_changed', next)
        }}>{periods.map(value => <option key={value}>{value}</option>)}</select></label>
        <label><span>Chart type</span><select value={activeKind} onChange={event => {
          const next = event.target.value as ChartType
          setKind(next); log('chart_type_changed', next)
          if (next !== 'candles' && next !== 'line')
            void request('/usage/learning', { method: 'POST', body: { feature: 'advanced_chart' } }).catch(() => undefined)
        }}><option value="candles">Candlestick</option><option value="line">Line</option>
          {packEnabled && <optgroup label="Advanced charts">{Object.entries(advancedChartTypes).map(([value, label]) =>
            <option key={value} value={value}>{label}</option>)}</optgroup>}
        </select></label>
        {advance && <button type="button" aria-pressed={packEnabled} onClick={() => {
          setChartPack(!packEnabled)
          if (packEnabled) { setTool(undefined); setAnchors([]) }
          else void request('/usage/learning', { method: 'POST', body: { feature: 'advanced_chart' } }).catch(() => undefined)
        }}>Advanced charts</button>}
        {boxCharts.has(activeKind) && <label><span>Box size</span><input type="number" min={10 ** -precision} step="any"
          value={boxSize} onChange={event => setBoxSize(event.target.value)} placeholder="Auto" /></label>}
        <button type="button" aria-expanded={showStudies} onClick={() => setShowStudies(value => !value)}>Indicators</button>
        <button type="button" aria-expanded={tradingOpen} onClick={() => setTradingOpen(value => !value)}>Trade & portfolio</button>
        <button type="button" aria-expanded={learning === 'journal'}
          onClick={() => setLearning(value => value === 'journal' ? undefined : 'journal')}>Trade journal</button>
        <button type="button" aria-expanded={learning === 'analytics'}
          onClick={() => setLearning(value => value === 'analytics' ? undefined : 'analytics')}>Analytics</button>
        <button type="button" aria-expanded={learning === 'replay'}
          onClick={() => setLearning(value => value === 'replay' ? undefined : 'replay')}>Replay</button>
        {agent?.enabled && <button type="button" aria-expanded={agentOpen} onClick={() => setAgentOpen(open => !open)}>Assistant</button>}
        <label><span>Layout</span><select value={advance ? 'advanced' : 'simple'} onChange={event => setMode(event.target.value as Mode)} disabled={user.is_minor}>
          <option value="simple">Simple</option><option value="advanced">Advanced</option>
        </select></label>
      </div>
      {agent?.enabled && agentOpen && <Suspense fallback={<p role="status">Loading assistant…</p>}>
        <AgentPanel request={request} settings={agent} chartContext={item && { symbol: item.symbol, timeframe: period }}
          snapshot={() => snapshot.current?.()} onAction={agentAction} />
      </Suspense>}
      {learning && <Suspense fallback={<p role="status">Loading…</p>}>
        {learning === 'journal' && <TradeJournal request={request} language={user.language} />}
        {learning === 'analytics' && <TradeAnalytics request={request} />}
        {learning === 'replay' && <ReplayPanel request={request} item={item} />}
      </Suspense>}
      {showStudies && <section className="market-studies" aria-label="Indicators">
        <label>Search indicators<input type="search" value={studySearch} onChange={event => setStudySearch(event.target.value)} /></label>
        <div>{indicatorOptions.filter(value => value.toLowerCase().includes(studySearch.toLowerCase())).map(study => (
          <button key={study} type="button" aria-pressed={indicators.includes(study)} onClick={() => {
            if (indicators.includes(study)) setIndicators(indicators.filter(value => value !== study))
            else { setIndicators([...indicators, study]); log('indicator_added', study) }
          }}>{study}</button>
        ))}</div>
      </section>}
      {advance && <details className="market-drawing-tools" open={drawingOpen}
        onToggle={event => setDrawingOpen(event.currentTarget.open)}>
        <summary>Drawings</summary>
        <div className="market-controls" aria-label="Drawing tools">
          {basicTools.map(value => <button type="button" key={value.value} aria-pressed={tool === value.value}
            onClick={() => { setTool(tool === value.value ? undefined : value.value); setAnchors([]); setDrawError('') }}>{value.label}</button>)}
          {packEnabled && <label><span>Advanced drawing</span><select value={advancedDrawingTools.some(value => value.value === tool) ? tool : ''}
            onChange={event => { setTool(event.target.value as DrawingTool || undefined); setAnchors([]); setDrawError('') }}>
            <option value="">Select tool</option>{advancedDrawingTools.map(value =>
              <option key={value.value} value={value.value}>{value.label}</option>)}
          </select></label>}
          <button type="button" onClick={undo} disabled={!saved.undo.length}>Undo</button>
          <button type="button" onClick={() => { revise([]); setChosen('') }} disabled={!saved.current.length}>Clear</button>
          {!!saved.current.length && <label><span>Saved drawing</span><select value={chosen} onChange={event => {
            const id = event.target.value
            setChosen(id)
            setFibInput((saved.current.find(drawing => drawing.id === id)?.levels ?? fibDefaults).join(', '))
          }}>
            <option value="">Select drawing</option>{saved.current.map((drawing, index) => <option value={drawing.id} key={drawing.id}>
              {tools.find(value => value.value === drawing.tool)?.label} {index + 1}
            </option>)}</select></label>}
          <button type="button" disabled={!chosen} onClick={() => { revise(saved.current.filter(drawing => drawing.id !== chosen)); setChosen('') }}>Delete</button>
        </div>
        {(isFib(tool) || isFib(selectedDrawing?.tool)) && <div className="market-controls">
          <label><span>Fibonacci levels</span><input value={fibInput} onChange={event => setFibInput(event.target.value)} /></label>
          {!tool && selectedDrawing && <button type="button" disabled={!readFib()} onClick={() => {
            const levels = readFib()
            revise(saved.current.map(drawing => drawing.id === chosen ? { ...drawing, levels } : drawing))
          }}>Apply levels</button>}
        </div>}
      </details>}
      {visible && bars.length > 0 ? <Suspense fallback={<div className="market-skeleton" role="status">Loading chart…</div>}>
        <MarketChart snapshot={snapshot} key={`${symbol}:${period}`} bars={bars} kind={activeKind} precision={precision} indicators={indicators}
          boxSize={Math.max(10 ** -precision, Number(boxSize)) === Number(boxSize) ? Number(boxSize) : undefined}
          onStroke={packEnabled && tool === 'pen' ? finishDrawing : undefined}
          drawings={saved.current} draft={draft} chosen={chosen} selectAnchor={place} toolsEnabled={advance} />
      </Suspense> : <div className="market-skeleton" role="status">
        {result?.historyUnavailable ? <><p>Market data is temporarily unavailable.</p>
          <button type="button" onClick={() => setRetry(value => value + 1)}>Retry chart</button></> : visible ? 'Loading candles…' : 'Chart paused'}
      </div>}
      {advance && activeTool && <form className="market-anchor" onSubmit={event => {
        event.preventDefault()
        const at = anchorTime ? Number(anchorTime) : last?.time
        const price = priceEntry ? Number(priceEntry) : last?.close
        if (at != null && price != null && Number.isFinite(price) && price > 0) place({ time: at, price })
      }}>
        <p role="status">{drawError || (activeTool.points
          ? `${activeTool.label}: ${anchors.length + 1} of ${activeTool.points}${activeTool.value === 'rr' ? ` · ${['Entry', 'Stop', 'Target'][anchors.length]}` : ''}`
          : `${activeTool.label}: ${anchors.length} points placed`)}</p>
        <label>Candle<select value={anchorTime} onChange={event => setAnchorTime(event.target.value)}>
          <option value="">Latest candle</option>{bars.slice(-100).reverse().map(bar => <option key={bar.time} value={bar.time}>
            {new Date(bar.time * 1000).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })}
          </option>)}
        </select></label>
        <label>Price<input type="number" min="0.00000001" step="any" value={priceEntry} onChange={event => setPriceEntry(event.target.value)} /></label>
        <button type="submit" disabled={!bars.length}>Place point</button>
        {!activeTool.points && <button type="button" disabled={anchors.length < 2}
          onClick={() => finishDrawing(anchors)}>Finish drawing</button>}
      </form>}
      <footer className="market-notes">
        {closed && hours?.next_open && <span>Next open {new Date(hours.next_open).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })} IST</span>}
        {result?.cached && <span>Showing saved candles</span>}
        {bars.length > 0 && result?.historyUnavailable && <>
          <span>History is temporarily unavailable.</span>
          <button type="button" onClick={() => setRetry(value => value + 1)}>Retry history</button>
        </>}
        {result?.history?.approximate_limit_days && <span>History limit ≈ {result.history.approximate_limit_days} days for {period}</span>}
        {item?.quote_per_units === 100 && <span>Prices in INR per 100 JPY</span>}
        {item?.asset === 'index' && <span>Index charts are view only.</span>}
        {result?.history?.possible_split && <span>Large overnight price change. Possible corporate action.</span>}
      </footer>
      {tradingOpen && item && <Suspense fallback={<p role="status">Loading trading…</p>}>
        <TradingPanel item={item} advanced={advance} minor={user.is_minor} request={request} closed={closed}
          getToken={getToken} renewToken={renewToken} visible={visible} selectSymbol={selectSymbol} />
      </Suspense>}
    </section>
  </section>
}
