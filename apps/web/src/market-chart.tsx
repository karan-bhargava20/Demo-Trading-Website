import { useEffect, useRef } from 'react'
import { CandlestickSeries, ColorType, HistogramSeries, LineSeries, createChart } from 'lightweight-charts'
import type { IChartApi, ISeriesApi, SeriesType, UTCTimestamp } from 'lightweight-charts'
import type { Bar } from './market-data'
import type { Anchor, Drawing } from './market-drawings'
import { indicatorPoints, type Indicator } from './market-indicators'

export type ChartType = 'candles' | 'line'

function reusePrefix(before: Bar[], current: Bar[]) {
  return before.length > 0 && current.length >= before.length && current.length <= before.length + 1 &&
    before.slice(0, -1).every((bar, index) => bar === current[index]) && before.at(-1)?.time === current[before.length - 1]?.time
}

export default function MarketChart({ bars, kind, precision, indicators, drawings, draft, chosen, selectAnchor, toolsEnabled }: {
  bars: Bar[]; kind: ChartType; precision: number; indicators: Indicator[]; drawings: Drawing[]; draft: Drawing | null;
  chosen: string; selectAnchor: (anchor: Anchor) => void; toolsEnabled: boolean;
}) {
  const target = useRef<HTMLDivElement>(null)
  const runtime = useRef<{ chart: IChartApi; main: ISeriesApi<SeriesType>; extras: Map<Indicator, ISeriesApi<SeriesType>> }>()
  const drawingFactory = useRef<Awaited<typeof import('./market-drawings')>['createDrawingPrimitive']>()
  const primitive = useRef<ReturnType<NonNullable<typeof drawingFactory.current>>>()
  const latest = useRef({ bars, selectAnchor, toolsEnabled, drawings, draft, chosen })
  latest.current = { bars, selectAnchor, toolsEnabled, drawings, draft, chosen }
  const previous = useRef<Bar[]>([])

  useEffect(() => {
    const node = target.current
    if (!node) return
    const palette = getComputedStyle(node)
    const background = palette.getPropertyValue('--chart-bg').trim() || '#111b2b'
    const color = palette.getPropertyValue('--chart-text').trim() || '#9eabc0'
    const grid = palette.getPropertyValue('--chart-grid').trim() || '#223249'
    const chart = createChart(node, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: background }, textColor: color, attributionLogo: true },
      grid: { vertLines: { color: grid }, horzLines: { color: grid } },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: grid },
      rightPriceScale: { borderColor: grid },
      handleScale: { pinch: true, mouseWheel: true, axisPressedMouseMove: true },
      handleScroll: { pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      localization: {
        timeFormatter: (date: unknown) => typeof date === 'number'
          ? new Intl.DateTimeFormat('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' }).format(date * 1000)
          : String(date),
      },
    })
    const priceFormat = { type: 'price' as const, precision, minMove: 10 ** -precision }
    const main: ISeriesApi<SeriesType> = kind === 'candles'
      ? chart.addSeries(CandlestickSeries, { upColor: '#27b59b', downColor: '#e86579', borderVisible: false,
          wickUpColor: '#27b59b', wickDownColor: '#e86579', priceFormat })
      : chart.addSeries(LineSeries, { color: '#698dff', lineWidth: 2, priceFormat })
    const extras = new Map<Indicator, ISeriesApi<SeriesType>>()
    let pane = 1
    for (const study of indicators) {
      const extra = study === 'Volume'
        ? chart.addSeries(HistogramSeries, { title: 'Volume', priceFormat: { type: 'volume' } }, pane++)
        : chart.addSeries(LineSeries, { title: study === 'RSI' ? 'RSI 14' : `${study} 20`,
            color: study === 'EMA' ? '#d594ed' : study === 'SMA' ? '#eda869' : '#7eacf9', lineWidth: 1 }, study === 'RSI' ? pane++ : 0)
      extras.set(study, extra)
    }
    for (const subpane of chart.panes().slice(1)) subpane.setStretchFactor(0.24)
    runtime.current = { chart, main, extras }
    previous.current = []
    if (drawingFactory.current && latest.current.toolsEnabled) {
      primitive.current = drawingFactory.current()
      main.attachPrimitive(primitive.current)
    }
    chart.subscribeClick(event => {
      if (!latest.current.toolsEnabled || typeof event.time !== 'number' || !event.point) return
      const price = main.coordinateToPrice(event.point.y)
      if (price != null && price > 0) latest.current.selectAnchor({ time: event.time, price })
    })
    return () => {
      primitive.current = undefined
      runtime.current = undefined
      chart.remove()
    }
  }, [kind, precision, indicators])

  useEffect(() => {
    const instance = runtime.current
    if (!instance) return
    const { chart, main, extras } = instance
    const before = previous.current
    const shouldUpdate = reusePrefix(before, bars)
    const mapBar = (bar: Bar) => kind === 'candles'
      ? { ...bar, time: bar.time as UTCTimestamp }
      : { time: bar.time as UTCTimestamp, value: bar.close }
    if (shouldUpdate) {
      for (const bar of bars.slice(before.length - 1)) main.update(mapBar(bar))
    } else {
      main.setData(bars.map(mapBar))
    }
    for (const [key, series] of extras) {
      const points = indicatorPoints(key, bars).map(point => ({ ...point, time: point.time as UTCTimestamp }))
      if (shouldUpdate) {
        for (const point of points.filter(point => point.time >= bars[before.length - 1].time)) series.update(point)
      } else series.setData(points)
    }
    if (bars.length && !before.length) chart.timeScale().fitContent()
    previous.current = bars
    primitive.current?.set(draft ? [...drawings, draft] : drawings, chosen, bars.map(bar => bar.time))
  }, [bars, kind, precision, indicators, drawings, draft, chosen])

  useEffect(() => {
    let alive = true
    if (toolsEnabled) {
      void import('./market-drawings').then(({ createDrawingPrimitive }) => {
        drawingFactory.current = createDrawingPrimitive
        if (!alive || !runtime.current || primitive.current) return
        primitive.current = createDrawingPrimitive()
        runtime.current.main.attachPrimitive(primitive.current)
        const { drawings: stored, draft: preview, chosen: selected, bars: points } = latest.current
        primitive.current.set(preview ? [...stored, preview] : stored, selected, points.map(bar => bar.time))
      })
    } else if (primitive.current && runtime.current) {
      runtime.current.main.detachPrimitive(primitive.current)
      primitive.current = undefined
    }
    return () => { alive = false }
  }, [toolsEnabled])

  return <div ref={target} className="market-canvas" role="img" aria-label={`${kind === 'candles' ? 'Candlestick' : 'Line'} price chart`} />
}
