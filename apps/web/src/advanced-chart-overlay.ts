import type { ISeriesPrimitive, Time, UTCTimestamp } from 'lightweight-charts'
import type { Bar } from './market-data'

type Mode = 'volume_candles' | 'point_figure' | 'kagi'
type Attachment = Parameters<NonNullable<ISeriesPrimitive<Time>['attached']>>[0]
type Views = NonNullable<ReturnType<NonNullable<ISeriesPrimitive<Time>['paneViews']>>>

export class AdvancedChartOverlay implements ISeriesPrimitive<Time> {
  private attachedTo?: Attachment
  private bars: Bar[] = []
  private box = 1
  private readonly views: Views = [{
    renderer: () => ({ draw: target => target.useMediaCoordinateSpace(({ context, mediaSize }) => {
      this.draw(context, mediaSize.width)
    }) }),
  }]

  constructor(private mode: Mode) {}
  attached(parameters: Attachment) { this.attachedTo = parameters }
  detached() { this.attachedTo = undefined }
  paneViews() { return this.views }

  set(bars: Bar[], box: number) {
    this.bars = bars
    this.box = box
    this.attachedTo?.requestUpdate()
  }

  private draw(ctx: CanvasRenderingContext2D, width: number) {
    const target = this.attachedTo
    if (!target) return
    const scale = target.chart.timeScale()
    const max = Math.max(1, ...this.bars.map(bar => bar.volume))
    let lastX: number | null = null
    let oldHigh = -Infinity, oldLow = Infinity, thick = false
    ctx.save()
    for (const [index, bar] of this.bars.entries()) {
      const x = scale.timeToCoordinate(bar.time as UTCTimestamp)
      const y = (price: number) => target.series.priceToCoordinate(price)
      const open = y(bar.open), close = y(bar.close), high = y(bar.high), low = y(bar.low)
      if (x == null || open == null || close == null || high == null || low == null) continue
      const previous = index ? scale.timeToCoordinate(this.bars[index - 1].time as UTCTimestamp) : null
      const spacing = Math.max(2, Math.abs(x - (previous ?? x - 8)))
      const up = bar.close >= bar.open
      ctx.fillStyle = ctx.strokeStyle = up ? '#27b59b' : '#e86579'
      ctx.lineWidth = 1
      ctx.beginPath()
      if (this.mode === 'kagi') {
        if (bar.close > oldHigh) thick = true
        if (bar.close < oldLow) thick = false
        ctx.lineWidth = thick ? 3 : 1.4
        ctx.strokeStyle = thick ? '#27b59b' : '#e86579'
        ctx.moveTo(lastX ?? x, open)
        ctx.lineTo(x, open)
        ctx.lineTo(x, close)
        lastX = x
        if (up) oldHigh = bar.close
        else oldLow = bar.close
      } else if (x < -spacing || x > width + spacing) {
        continue
      } else if (this.mode === 'volume_candles') {
        const body = Math.max(2, spacing * (.18 + .7 * Math.sqrt(bar.volume / max)))
        ctx.moveTo(x, high); ctx.lineTo(x, low)
        ctx.fillRect(x - body / 2, Math.min(open, close), body, Math.max(1, Math.abs(close - open)))
      } else {
        const radius = Math.max(1, Math.min(spacing / 3, this.box > 0 ? Math.abs(y(bar.open + this.box)! - open) / 2 : 2))
        const boxes = Math.min(512, Math.round(Math.abs(bar.close - bar.open) / this.box) + 1)
        for (let index = 0; index < boxes; index++) {
          const pixel = y(bar.open + (up ? 1 : -1) * index * this.box)
          if (pixel == null) continue
          if (up) {
            ctx.moveTo(x - radius, pixel - radius); ctx.lineTo(x + radius, pixel + radius)
            ctx.moveTo(x - radius, pixel + radius); ctx.lineTo(x + radius, pixel - radius)
          } else {
            ctx.moveTo(x + radius, pixel); ctx.arc(x, pixel, radius, 0, Math.PI * 2)
          }
        }
      }
      ctx.stroke()
    }
    ctx.restore()
  }
}
