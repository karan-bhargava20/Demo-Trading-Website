export const advancedChartTypes = {
  bars: 'Bars', hollow: 'Hollow Candles', markers: 'Line with markers', area: 'Area',
  baseline: 'Baseline', heikin_ashi: 'Heikin Ashi', renko: 'Renko', line_break: 'Line Break',
  kagi: 'Kagi', point_figure: 'Point & Figure', volume_candles: 'Volume Candles',
  columns: 'Columns', high_low: 'High-Low', step: 'Step Line', hlc_area: 'HLC Area', range: 'Range Bars',
} as const

export type AdvancedChartType = keyof typeof advancedChartTypes
export type ChartType = 'candles' | 'line' | AdvancedChartType
export const boxCharts = new Set<ChartType>(['renko', 'kagi', 'point_figure', 'range'])
