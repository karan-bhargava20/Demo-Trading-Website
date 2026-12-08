import type { Bar } from './market-data'

export type Indicator = 'EMA' | 'SMA' | 'RSI' | 'Volume'
export const indicatorOptions: readonly Indicator[] = ['EMA', 'SMA', 'RSI', 'Volume']
type Point = { time: number; value: number; color?: string }

export function indicatorPoints(indicator: Indicator, bars: Bar[]): Point[] {
  if (indicator === 'Volume') {
    return bars.map(({ time, volume, close, open }) => ({ time, value: volume, color: close >= open ? '#2aa99380' : '#ea667c80' }))
  }
  if (indicator === 'RSI') {
    const length = 14
    let gain = 0
    let loss = 0
    const points: Point[] = []
    for (let index = 1; index < bars.length; index++) {
      const change = bars[index].close - bars[index - 1].close
      const up = Math.max(0, change)
      const down = Math.max(0, -change)
      if (index <= length) {
        gain += up / length
        loss += down / length
      } else {
        gain = (gain * (length - 1) + up) / length
        loss = (loss * (length - 1) + down) / length
      }
      if (index >= length) points.push({ time: bars[index].time, value: loss === 0 ? (gain === 0 ? 50 : 100) : 100 - 100 / (1 + gain / loss) })
    }
    return points
  }
  const length = 20
  const smoothing = 2 / (length + 1)
  let sum = 0
  let ema = 0
  const points: Point[] = []
  for (let index = 0; index < bars.length; index++) {
    const bar = bars[index]
    sum += bar.close
    if (index >= length) sum -= bars[index - length].close
    if (index < length - 1) continue
    ema = index === length - 1 ? sum / length : ema + smoothing * (bar.close - ema)
    points.push({ time: bar.time, value: indicator === 'EMA' ? ema : sum / length })
  }
  return points
}
