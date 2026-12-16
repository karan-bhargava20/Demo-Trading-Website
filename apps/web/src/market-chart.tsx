import { useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react'
import { AreaSeries, BarSeries, BaselineSeries, CandlestickSeries, ColorType, HistogramSeries, LineSeries, LineType, createChart } from 'lightweight-charts'
import type { Coordinate, IChartApi, ISeriesApi, SeriesType, UTCTimestamp } from 'lightweight-charts'
import type { Bar } from './market-data'
import type { Anchor, Drawing } from './market-drawings'
import { indicatorPoints, type Indicator } from './market-indicators'
import type { ChartType } from './advanced-chart-types'
import type { AdvancedChartOverlay } from './advanced-chart-overlay'

export type { ChartType } from './advanced-chart-types'
type OverlayMode = 'volume_candles' | 'point_figure' | 'kagi'
const isOverlay = (kind: ChartType): kind is OverlayMode =>
  kind === 'volume_candles' || kind === 'point_figure' || kind === 'kagi'

function reusePrefix(before: Bar[], current: Bar[]) {
  return before.length > 0 && current.length >= before.length && current.length <= before.length + 1 &&
    before.slice(0, -1).every((bar, index) => bar === current[index]) && before.at(-1)?.time === current[before.length - 1]?.time
}

export default function MarketChart({ bars, kind, precision, indicators, drawings, draft, chosen, selectAnchor, toolsEnabled,
  boxSize, onStroke, snapshot }: {
  bars: Bar[]; kind: ChartType; precision: number; indicators: Indicator[]; drawings: Drawing[]; draft: Drawing | null;
  chosen: string; selectAnchor: (anchor: Anchor) => void; toolsEnabled: boolean; boxSize?: number
  onStroke?: (anchors: Anchor[]) => void;
  snapshot?: MutableRefObject<(() => string | undefined) | undefined>;
}) {
  const target = useRef<HTMLDivElement>(null)
  const runtime = useRef<{ chart: IChartApi; main: ISeriesApi<SeriesType>; extras: Map<Indicator, ISeriesApi<SeriesType>>;
    hlc?: [ISeriesApi<'Line'>, ISeriesApi<'Line'>]; overlay?: AdvancedChartOverlay }>()
  const drawingFactory = useRef<Awaited<typeof import('./market-drawings')>['createDrawingPrimitive']>()
  const primitive = useRef<ReturnType<NonNullable<typeof drawingFactory.current>>>()
  const [pack, setPack] = useState<{
    transform: typeof import('./advanced-chart-transforms').transformChart
    Overlay: typeof import('./advanced-chart-overlay').AdvancedChartOverlay
  }>()
  const advanced = kind !== 'line' && kind !== 'candles'
  const box = boxSize && boxSize > 0 ? boxSize : Math.max(10 ** -precision, (bars[0]?.close ?? 100) / 100)
  const chartBars = useMemo(() => advanced && pack ? pack.transform(kind, bars, box) : bars, [advanced, pack, kind, bars, box])
  const latest = useRef({ bars: chartBars, selectAnchor, toolsEnabled, drawings, draft, chosen })
  latest.current = { bars: chartBars, selectAnchor, toolsEnabled, drawings, draft, chosen }
  const previous = useRef<Bar[]>([])
  const stroke = useRef<Anchor[]>([])

  function addStrokePoint(localX: number, localY: number) {
    const instance = runtime.current
    if (!instance || stroke.current.length >= 200) return
    const time = instance.chart.timeScale().coordinateToTime(localX as Coordinate)
    const price = instance.main.coordinateToPrice(localY as Coordinate)
    if (typeof time !== 'number' || price == null || price <= 0) return
    const before = stroke.current.at(-1)
    if (before && before.time === time && Math.abs(before.price - price) < 10 ** -precision) return
    stroke.current.push({ time, price })
    primitive.current?.set([...drawings, { id: 'pen-preview', tool: 'pen', points: [...stroke.current] }],
      chosen, chartBars.map(bar => bar.time))
  }

  useEffect(() => {
    let alive = true
    if (advanced && !pack) {
      void Promise.all([import('./advanced-chart-transforms'), import('./advanced-chart-overlay')]).then(([t, o]) => {
        if (alive) setPack({ transform: t.transformChart, Overlay: o.AdvancedChartOverlay })
      })
    }
    return () => { alive = false }
  }, [advanced, pack])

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
    const colors = { upColor: '#27b59b', downColor: '#e86579', priceFormat }
    let main: ISeriesApi<SeriesType>
    let overlay: AdvancedChartOverlay | undefined
    let hlc: [ISeriesApi<'Line'>, ISeriesApi<'Line'>] | undefined
    if (kind === 'bars' || kind === 'high_low') {
      main = chart.addSeries(BarSeries, { ...colors, openVisible: kind === 'bars' })
    } else if (kind === 'area' || kind === 'hlc_area') {
      main = chart.addSeries(AreaSeries, { lineColor: '#698dff', topColor: '#698dff75', bottomColor: '#698dff06', priceFormat })
      if (kind === 'hlc_area') {
        hlc = [chart.addSeries(LineSeries, { color: '#27b59b', lineWidth: 1, priceFormat }),
          chart.addSeries(LineSeries, { color: '#e86579', lineWidth: 1, priceFormat })]
      }
    } else if (kind === 'baseline') {
      main = chart.addSeries(BaselineSeries, { baseValue: { type: 'price', price: latest.current.bars[0]?.close ?? 0 }, priceFormat })
    } else if (kind === 'columns') {
      main = chart.addSeries(HistogramSeries, { priceFormat: { type: 'volume' } })
    } else if (kind === 'line' || kind === 'markers' || kind === 'step') {
      main = chart.addSeries(LineSeries, { color: '#698dff', lineWidth: 2, priceFormat,
        lineType: kind === 'step' ? LineType.WithSteps : LineType.Simple, pointMarkersVisible: kind === 'markers' })
    } else {
      const custom = isOverlay(kind)
      main = chart.addSeries(CandlestickSeries, { ...colors,
        upColor: custom || kind === 'hollow' ? 'transparent' : colors.upColor,
        downColor: custom ? 'transparent' : colors.downColor, borderVisible: kind === 'hollow', wickVisible: !custom,
        borderUpColor: colors.upColor, borderDownColor: colors.downColor, wickUpColor: colors.upColor, wickDownColor: colors.downColor })
      if (custom && pack) {
        overlay = new pack.Overlay(kind)
        main.attachPrimitive(overlay)
      }
    }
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
    runtime.current = { chart, main, extras, overlay, hlc }
    if (snapshot) snapshot.current = () => {
      const source = chart.takeScreenshot()
      if (!source.width || !source.height) return undefined
      const ratio = Math.min(1, 1280 / source.width, 960 / source.height)
      const resized = document.createElement('canvas')
      resized.width = Math.max(1, Math.round(source.width * ratio))
      resized.height = Math.max(1, Math.round(source.height * ratio))
      const context = resized.getContext('2d')
      if (!context) return undefined
      context.drawImage(source, 0, 0, resized.width, resized.height)
      return resized.toDataURL('image/jpeg', 0.82)
    }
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
      if (snapshot) snapshot.current = undefined
      chart.remove()
    }
  }, [kind, precision, indicators, pack])

  useEffect(() => {
    const instance = runtime.current
    if (!instance) return
    const { chart, main, extras, hlc, overlay } = instance
    const before = previous.current
    const shouldUpdate = !advanced && reusePrefix(before, chartBars)
    const mapBar = (bar: Bar, index: number) => {
      const time = bar.time as UTCTimestamp
      if (kind === 'columns') return { time, value: bar.volume, color: bar.close >= bar.open ? '#27b59b' : '#e86579' }
      if (['line', 'markers', 'area', 'baseline', 'step', 'hlc_area'].includes(kind)) return { time, value: bar.close }
      if (kind === 'hollow') {
        const stroke = bar.close >= (chartBars[index - 1]?.close ?? bar.open) ? '#27b59b' : '#e86579'
        return { ...bar, time, color: bar.close >= bar.open ? 'transparent' : stroke, borderColor: stroke, wickColor: stroke }
      }
      return { ...bar, time }
    }
    if (kind === 'baseline' && chartBars.length) (main as ISeriesApi<'Baseline'>)
      .applyOptions({ baseValue: { type: 'price', price: chartBars[0].close } })
    if (shouldUpdate) {
      for (let index = before.length - 1; index < chartBars.length; index++) main.update(mapBar(chartBars[index], index))
    } else {
      main.setData(chartBars.map(mapBar))
    }
    hlc?.[0].setData(chartBars.map(bar => ({ time: bar.time as UTCTimestamp, value: bar.high })))
    hlc?.[1].setData(chartBars.map(bar => ({ time: bar.time as UTCTimestamp, value: bar.low })))
    overlay?.set(chartBars, box)
    for (const [key, series] of extras) {
      const points = indicatorPoints(key, chartBars).map(point => ({ ...point, time: point.time as UTCTimestamp }))
      if (shouldUpdate) {
        for (const point of points.filter(point => point.time >= bars[before.length - 1].time)) series.update(point)
      } else series.setData(points)
    }
    if (chartBars.length && !before.length) chart.timeScale().fitContent()
    previous.current = chartBars
    primitive.current?.set(draft ? [...drawings, draft] : drawings, chosen, chartBars.map(bar => bar.time))
  }, [chartBars, kind, precision, indicators, drawings, draft, chosen, advanced, box, pack])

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

  return <div ref={target} className="market-canvas" role="img" style={onStroke ? { touchAction: 'none' } : undefined}
    onPointerDownCapture={onStroke ? event => {
      event.preventDefault()
      event.stopPropagation()
      event.currentTarget.setPointerCapture(event.pointerId)
      stroke.current = []
      const bounds = event.currentTarget.getBoundingClientRect()
      addStrokePoint(event.clientX - bounds.left, event.clientY - bounds.top)
    } : undefined}
    onPointerMoveCapture={onStroke ? event => {
      if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
      event.stopPropagation()
      const bounds = event.currentTarget.getBoundingClientRect()
      addStrokePoint(event.clientX - bounds.left, event.clientY - bounds.top)
    } : undefined}
    onPointerUpCapture={onStroke ? event => {
      event.stopPropagation()
      if (stroke.current.length >= 2) onStroke(stroke.current)
      stroke.current = []
    } : undefined}
    onPointerCancel={() => {
      stroke.current = []
      primitive.current?.set(drawings, chosen, chartBars.map(bar => bar.time))
    }}
    aria-label={`${kind === 'candles' ? 'Candlestick' : kind === 'line' ? 'Line' : kind.replaceAll('_', ' ')} price chart`} />
}
