import { fibDefaults } from './advanced-drawing-tools'
import type { Anchor, Drawing } from './market-drawings'

type Point = { x: number; y: number }

export function paintAdvanced(
  ctx: CanvasRenderingContext2D, drawing: Drawing, coordinate: (anchor: Anchor) => Point | null,
  priceY: (price: number) => number | null, width: number, height: number,
) {
  const visible = drawing.points.map(coordinate)
  const [a, b, c] = visible
  if (!a) return
  const line = (start: Point, end: Point) => {
    ctx.moveTo(start.x, start.y)
    ctx.lineTo(end.x, end.y)
  }
  const label = (value: string, x: number, y: number) => {
    ctx.font = '12px system-ui'
    ctx.fillStyle = ctx.strokeStyle
    ctx.fillText(value, x + 4, y - 5)
  }
  const trace = () => {
    let previous: Point | null = null
    for (const point of visible) {
      if (previous && point) line(previous, point)
      previous = point
    }
  }
  if (drawing.tool === 'cross_line') {
    line({ x: a.x, y: 0 }, { x: a.x, y: height })
    line({ x: 0, y: a.y }, { x: width, y: a.y })
    return
  }
  if (!b) return
  const [first, second, third] = drawing.points
  const dx = b.x - a.x, dy = b.y - a.y
  switch (drawing.tool) {
    case 'ray': {
      if (dx === 0) line(a, { x: a.x, y: dy < 0 ? 0 : height })
      else {
        const x = dx > 0 ? width : 0
        line(a, { x, y: a.y + dy * (x - a.x) / dx })
      }
      return
    }
    case 'rectangle':
    case 'price_range':
      ctx.fillStyle = '#7394ff26'
      ctx.fillRect(a.x, a.y, dx, dy)
      ctx.rect(a.x, a.y, dx, dy)
      if (drawing.tool === 'price_range')
        label(`${(second.price - first.price).toPrecision(5)} (${((second.price / first.price - 1) * 100).toFixed(2)}%)`, b.x, b.y)
      return
    case 'fib_retrace':
    case 'fib_extend': {
      if (drawing.tool === 'fib_extend' && (!third || !c)) { line(a, b); return }
      const base = drawing.tool === 'fib_extend' ? third.price : second.price
      const delta = drawing.tool === 'fib_extend' ? second.price - first.price : first.price - second.price
      for (const ratio of drawing.levels ?? fibDefaults) {
        const price = base + delta * ratio
        const y = priceY(price)
        if (y == null) continue
        line({ x: c?.x ?? Math.min(a.x, b.x), y }, { x: width, y })
        label(`${(ratio * 100).toFixed(1)}% · ${price.toPrecision(6)}`, c?.x ?? Math.min(a.x, b.x), y)
      }
      return
    }
    case 'channel':
      line(a, b)
      if (c && dx && third) {
        const rise = second.price - first.price
        const progress = (third.time - first.time) / (second.time - first.time)
        const offset = third.price - first.price - rise * progress
        const start = priceY(first.price + offset), end = priceY(second.price + offset)
        if (start != null && end != null) {
          line({ x: a.x, y: start }, { x: b.x, y: end })
          line({ x: a.x, y: (a.y + start) / 2 }, { x: b.x, y: (b.y + end) / 2 })
        }
      }
      return
    case 'info_line':
      line(a, b)
      label(`${(second.price - first.price).toPrecision(5)} · ${Math.floor(Math.abs(second.time - first.time) / 60)} min`, b.x, b.y)
      return
    case 'trend_angle':
      line(a, b)
      label(`${(Math.atan2(-dy, Math.abs(dx)) * 180 / Math.PI).toFixed(1)}°`, b.x, b.y)
      return
    case 'arrow': {
      line(a, b)
      const angle = Math.atan2(dy, dx)
      for (const turn of [-.45, .45]) line(b, { x: b.x - 12 * Math.cos(angle + turn), y: b.y - 12 * Math.sin(angle + turn) })
      return
    }
    case 'elliott':
    case 'xabcd':
      trace()
      visible.forEach((point, index) => {
        if (point) label((drawing.tool === 'elliott' ? '012345' : 'XABCD')[index], point.x, point.y)
      })
      return
    default:
      trace()
  }
}
