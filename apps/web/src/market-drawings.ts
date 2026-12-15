import type { ISeriesPrimitive, Time, UTCTimestamp } from 'lightweight-charts'
import type { AdvancedDrawingTool } from './advanced-drawing-tools'

type BasicDrawingTool = 'trend' | 'horizontal' | 'vertical' | 'rr'
export type DrawingTool = BasicDrawingTool | AdvancedDrawingTool
export interface Anchor { time: number; price: number }
export interface Drawing { id: string; tool: DrawingTool; points: Anchor[]; levels?: number[] }
const basicTools: DrawingTool[] = ['trend', 'horizontal', 'vertical', 'rr']

export function rewardRisk(entry: number, stop: number, target: number) {
  const risk = Math.abs(entry - stop), reward = Math.abs(target - entry)
  if (!Number.isFinite(risk) || !Number.isFinite(reward) || (stop - entry) * (target - entry) >= 0) return undefined
  return { risk, reward, ratio: reward / risk }
}
type Attachment = Parameters<NonNullable<ISeriesPrimitive<Time>['attached']>>[0]
type Views = NonNullable<ReturnType<NonNullable<ISeriesPrimitive<Time>['paneViews']>>>

class DrawingPrimitive implements ISeriesPrimitive<Time> {
  private chart?: Attachment
  private drawings: Drawing[] = []
  private active = ''
  private bars: number[] = []
  private paintAdvanced?: typeof import('./advanced-drawing-renderer').paintAdvanced
  private loading = false
  private readonly views: Views = [{
    renderer: () => ({ draw: target => target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      this.paint(context, mediaSize.width, mediaSize.height)
    }) }),
  }]

  attached(chart: Attachment) { this.chart = chart }
  detached() { this.chart = undefined }
  paneViews() { return this.views }

  set(drawings: Drawing[], active: string, bars: number[]) {
    this.drawings = drawings
    this.active = active
    this.bars = bars
    if (!this.paintAdvanced && !this.loading && drawings.some(drawing => !basicTools.includes(drawing.tool))) {
      this.loading = true
      void import('./advanced-drawing-renderer').then(module => {
        this.paintAdvanced = module.paintAdvanced
        this.chart?.requestUpdate()
      }).finally(() => { this.loading = false })
    }
    this.chart?.requestUpdate()
  }

  private xAt(time: number) {
    const scale = this.chart?.chart.timeScale()
    const exact = scale?.timeToCoordinate(time as UTCTimestamp)
    if (exact != null) return exact
    let low = 0, high = this.bars.length
    while (low < high) {
      const middle = (low + high) >>> 1
      if (this.bars[middle] < time) low = middle + 1
      else high = middle
    }
    if (low === 0 || low >= this.bars.length) return null
    return scale?.timeToCoordinate(this.bars[low - 1] as UTCTimestamp) ?? null
  }

  private paint(ctx: CanvasRenderingContext2D, width: number, height: number) {
    const series = this.chart?.series
    if (!series) return
    for (const drawing of this.drawings) {
      const [first, second, third] = drawing.points
      if (!first) continue
      const x = this.xAt(first.time)
      const y = series.priceToCoordinate(first.price)
      ctx.save()
      ctx.strokeStyle = this.active === drawing.id ? '#ffc16c' : '#7394ff'
      ctx.lineWidth = this.active === drawing.id ? 2 : 1.5
      ctx.beginPath()
      if (drawing.tool === 'horizontal' && y != null) {
        ctx.moveTo(0, y)
        ctx.lineTo(width, y)
      } else if (drawing.tool === 'vertical' && x != null) {
        ctx.moveTo(x, 0)
        ctx.lineTo(x, height)
      } else if (drawing.tool === 'trend' && second && x != null && y != null) {
        const endX = this.xAt(second.time)
        const endY = series.priceToCoordinate(second.price)
        if (endX != null && endY != null) {
          ctx.moveTo(x, y)
          ctx.lineTo(endX, endY)
        }
      } else if (drawing.tool === 'rr' && second && third && x != null && y != null) {
        const stop = series.priceToCoordinate(second.price)
        const target = series.priceToCoordinate(third.price)
        const right = Math.max(x + 70, this.xAt(third.time) ?? x + width / 4)
        if (stop != null && target != null) {
          ctx.fillStyle = '#e8567170'
          ctx.fillRect(x, Math.min(y, stop), right - x, Math.abs(stop - y))
          ctx.fillStyle = '#21a88e70'
          ctx.fillRect(x, Math.min(y, target), right - x, Math.abs(target - y))
          for (const level of [y, stop, target]) {
            ctx.moveTo(x, level)
            ctx.lineTo(right, level)
          }
          ctx.font = '12px system-ui'
          ctx.fillStyle = '#f8fafc'
          const metrics = rewardRisk(first.price, second.price, third.price)
          if (metrics) ctx.fillText(`R:R 1:${metrics.ratio.toFixed(2)}`, x + 5, y - 5)
        }
      } else if (!basicTools.includes(drawing.tool)) {
        this.paintAdvanced?.(ctx, drawing, anchor => {
          const anchorX = this.xAt(anchor.time), anchorY = series.priceToCoordinate(anchor.price)
          return anchorX == null || anchorY == null ? null : { x: anchorX, y: anchorY }
        }, price => series.priceToCoordinate(price), width, height)
      }
      ctx.stroke()
      ctx.restore()
    }
  }
}

export function createDrawingPrimitive() { return new DrawingPrimitive() }
