import { useEffect, useState } from 'react'
import type { MarketRequest } from './market-data'
import { rupees } from './onboarding'
import './learning.css'

type Metrics = {
  outcomes: number; wins: number; losses: number; net_paise: number; win_rate_pct: number | null
  average_win_paise: number | null; average_loss_paise: number | null; expectancy_paise: number | null
  max_drawdown_paise: number; current_rule_streak: number; longest_rule_streak: number
  weekly_mistakes: Record<string, number>
}
const mistakeLabels: Record<string, string> = {
  FOMO: 'FOMO', MOVED_STOP_LOSS: 'Moved stop-loss', OVERSIZED: 'Oversized', NO_PLAN: 'No plan',
}
const amount = (value: number | null) => value === null ? '—' : rupees(value, 'en')

export default function TradeAnalytics({ request }: { request: MarketRequest }) {
  const [data, setData] = useState<Metrics>()
  const [combined, setCombined] = useState(false)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  const [review, setReview] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setData(undefined)
    setFailed(false)
    void request<Metrics>(`/analytics?include_replay=${combined}`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setData(result) })
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [combined, request, retry])
  useEffect(() => {
    void request('/usage/learning', { method: 'POST', body: { feature: 'analytics' } }).catch(() => undefined)
  }, [request])

  return <section className="learning-panel" aria-label="Trade analytics">
    <h2>Trade analytics</h2>
    <label className="learning-check"><input type="checkbox" checked={combined} onChange={event => setCombined(event.target.checked)} />
      Include replay outcomes
    </label>
    {failed && <div className="learning-actions"><p role="alert">Analytics could not load.</p>
      <button type="button" onClick={() => setRetry(value => value + 1)}>Retry</button></div>}
    {!data && !failed && <p role="status">Loading analytics…</p>}
    {data && <>
      <dl className="learning-metrics">{([
        ['Closed outcomes', String(data.outcomes)], ['Net realized P&L', amount(data.net_paise)],
        ['Win rate', data.win_rate_pct === null ? '—' : `${data.win_rate_pct}%`],
        ['Average win', amount(data.average_win_paise)], ['Average loss', amount(data.average_loss_paise)],
        ['Expectancy per outcome', amount(data.expectancy_paise)], ['Max realized drawdown', amount(data.max_drawdown_paise)],
        ['Current rule-following streak', String(data.current_rule_streak)],
        ['Longest rule-following streak', String(data.longest_rule_streak)],
      ]).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
      <p>Streaks count consecutive live trades with no mistake tag or journaled risk override.</p>
      <details onToggle={event => {
        if (event.currentTarget.open && !review) {
          setReview(true)
          void request('/usage/learning', { method: 'POST', body: { feature: 'weekly_review' } }).catch(() => undefined)
        }
      }}>
        <summary>Weekly review</summary>
        <p>Reflect on mistakes you tagged in your live journal this week.</p>
        {Object.keys(data.weekly_mistakes).length ? <ul>{Object.entries(data.weekly_mistakes).map(([tag, count]) =>
          <li key={tag}>{mistakeLabels[tag] ?? tag} · {count}</li>)}</ul> : <p>No mistakes tagged this week.</p>}
        {Object.keys(data.weekly_mistakes).length > 0 &&
          <p>Pick a tagged trade and record what you expected, what happened, and what you learned.</p>}
      </details>
    </>}
  </section>
}
