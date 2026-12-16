export const advancedDrawingTools = [
  { value: 'ray', label: 'Ray', points: 2 },
  { value: 'rectangle', label: 'Rectangle', points: 2 },
  { value: 'price_range', label: 'Price Range', points: 2 },
  { value: 'fib_retrace', label: 'Fibonacci Retracement', points: 2 },
  { value: 'fib_extend', label: 'Fibonacci Extension', points: 3 },
  { value: 'channel', label: 'Parallel Channel', points: 3 },
  { value: 'info_line', label: 'Info Line', points: 2 },
  { value: 'trend_angle', label: 'Trend Angle', points: 2 },
  { value: 'cross_line', label: 'Cross Line', points: 1 },
  { value: 'arrow', label: 'Arrow', points: 2 },
  { value: 'path', label: 'Path', points: 0 },
  { value: 'pen', label: 'Pen', points: 0 },
  { value: 'elliott', label: 'Elliott Impulse', points: 6 },
  { value: 'xabcd', label: 'XABCD', points: 5 },
] as const

export type AdvancedDrawingTool = typeof advancedDrawingTools[number]['value']
export const fibDefaults = [0, .236, .382, .5, .618, .786, 1, 1.618]
