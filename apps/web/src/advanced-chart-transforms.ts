import type { ChartType } from './advanced-chart-types'
import type { Bar } from './market-data'

function directed(source: Bar, open: number, close: number): Bar {
  return { ...source, open, close, low: Math.min(open, close), high: Math.max(open, close) }
}

export function heikinAshi(bars: Bar[]): Bar[] {
  let previous: Bar | undefined
  return bars.map(bar => {
    const close = (bar.open + bar.high + bar.low + bar.close) / 4
    const open = previous ? (previous.open + previous.close) / 2 : (bar.open + bar.close) / 2
    previous = { ...bar, open, close, high: Math.max(open, close, bar.high), low: Math.min(open, close, bar.low) }
    return previous
  })
}

export function lineBreak(bars: Bar[]): Bar[] {
  const result: Bar[] = []
  for (const bar of bars) {
    const last = result.at(-1)
    if (!last) {
      result.push(directed(bar, bar.open, bar.close))
      continue
    }
    const lines = result.slice(-3)
    const up = bar.close > (last.close >= last.open ? last.close : Math.max(...lines.map(line => line.high)))
    const down = bar.close < (last.close <= last.open ? last.close : Math.min(...lines.map(line => line.low)))
    if (up || down) result.push(directed(bar, up ? last.high : last.low, bar.close))
  }
  return result
}

export function renko(bars: Bar[], box: number): Bar[] {
  const result: Bar[] = []
  if (!bars.length || !(box > 0)) return result
  let level = bars[0].close
  let direction = 0
  let previousTime = bars[0].time
  for (const bar of bars.slice(1)) {
    const next = Math.sign(bar.close - level)
    const boxes = Math.floor(Math.abs(bar.close - level) / box + 1e-9)
    const reversal = direction !== 0 && next !== direction
    if (boxes >= (reversal ? 2 : 1)) {
      // Finite visual work even with a very small box or a discontinuity in the feed.
      const count = Math.min(boxes, 256) - Number(reversal)
      if (reversal) level += next * box
      for (let index = 0; index < count; index++) {
        const close = level + next * box
        result.push(directed({ ...bar, time: previousTime + (bar.time - previousTime) * (index + 1) / count,
          volume: bar.volume / count }, level, close))
        level = close
      }
      direction = next
    }
    previousTime = bar.time
  }
  return result
}

export function rangeBars(bars: Bar[], size: number): Bar[] {
  const result: Bar[] = []
  if (!bars.length || !(size > 0)) return result
  let open = bars[0].open, high = open, low = open, volume = 0, prior = bars[0].time - 1
  for (const bar of bars) {
    const completed: Bar[] = []
    const prices = bar.close >= bar.open ? [bar.open, bar.low, bar.high, bar.close]
      : [bar.open, bar.high, bar.low, bar.close]
    volume += bar.volume
    for (const price of prices) {
      let steps = 0
      while (Math.max(high, price) - Math.min(low, price) >= size && steps++ < 256) {
        const close = price > high ? low + size : high - size
        completed.push({ ...bar, open, close, high: Math.max(high, close), low: Math.min(low, close), volume })
        open = high = low = close
        volume = 0
      }
      high = Math.max(high, price); low = Math.min(low, price)
    }
    completed.forEach((point, index) => result.push({ ...point, time: prior + (bar.time - prior) * (index + 1) / completed.length }))
    prior = bar.time
  }
  return result
}

export function kagi(bars: Bar[], reversal: number): Bar[] {
  if (!bars.length || !(reversal > 0)) return []
  const result: Bar[] = []
  let start = bars[0].close, extreme = start, direction = 0, latest = bars[0]
  for (const bar of bars.slice(1)) {
    const move = Math.sign(bar.close - extreme)
    if (move && (!direction || move === direction)) {
      direction = move
      extreme = bar.close
      latest = bar
    } else if (move && Math.abs(bar.close - extreme) >= reversal) {
      result.push(directed(latest, start, extreme))
      start = extreme
      extreme = bar.close
      direction = move
      latest = bar
    }
  }
  if (direction) result.push(directed(latest, start, extreme))
  return result
}

export function pointFigure(bars: Bar[], size: number): Bar[] {
  if (!bars.length || !(size > 0)) return []
  const result: Bar[] = []
  let start = Math.round(bars[0].close / size), tip = start, direction = 0, latest = bars[0]
  for (const bar of bars.slice(1)) {
    const level = (bar.close - tip * size) / size
    const distance = Math.sign(level) * Math.floor(Math.abs(level) + 1e-9)
    const move = Math.sign(distance)
    if (move && (!direction || direction === move)) {
      direction = move
      tip += distance
      latest = bar
    } else if (Math.abs(distance) >= 3) {
      result.push(directed(latest, start * size, tip * size))
      start = tip + move
      tip += distance
      direction = move
      latest = bar
    }
  }
  if (direction) result.push(directed(latest, start * size, tip * size))
  return result
}

export function transformChart(kind: ChartType, bars: Bar[], boxSize: number): Bar[] {
  switch (kind) {
    case 'heikin_ashi': return heikinAshi(bars)
    case 'renko': return renko(bars, boxSize)
    case 'line_break': return lineBreak(bars)
    case 'kagi': return kagi(bars, boxSize)
    case 'point_figure': return pointFigure(bars, boxSize)
    case 'range': return rangeBars(bars, boxSize)
    case 'high_low': return bars.map(bar => ({ ...bar, open: bar.low, close: bar.high }))
    default: return bars
  }
}
