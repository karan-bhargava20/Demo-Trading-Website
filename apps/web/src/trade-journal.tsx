import { useEffect, useState } from 'react'
import { ApiError, type Language } from './account-api'
import type { MarketRequest } from './market-data'
import { rupees } from './onboarding'
import './learning.css'

const labels = {
  FOMO: { en: 'FOMO', hi: 'मौका छूटने का डर' },
  MOVED_STOP_LOSS: { en: 'Moved stop-loss', hi: 'स्टॉप-लॉस बदला' },
  OVERSIZED: { en: 'Oversized', hi: 'बहुत बड़ी पोज़िशन' },
  NO_PLAN: { en: 'No plan', hi: 'बिना योजना' },
}
type Mistake = keyof typeof labels
const mistakes = Object.keys(labels) as Mistake[]
type Entry = {
  id: string; trade_id: string; symbol: string; product: string; side: 'buy' | 'sell'; closed_at: string
  realized_paise: number; notes: string; tags: Mistake[]; auto_closed: boolean
}
type Page = {
  entries: Entry[]; next_cursor: string | null
  insufficient_funds: { id: string; symbol: string; updated_at: string }[]
}
const date = (value: string, lang: Language) => new Intl.DateTimeFormat(lang === 'hi' ? 'hi-IN' : 'en-IN',
  { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(value))

function JournalEntry({ entry, language, save }: {
  entry: Entry; language: Language; save: (notes: string, tags: Mistake[]) => Promise<void>
}) {
  const hi = language === 'hi'
  const [editing, setEditing] = useState(false)
  const [notes, setNotes] = useState(entry.notes)
  const [tags, setTags] = useState(entry.tags)
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState('')

  return <li className="learning-card">
    <div className="learning-heading">
      <h3>{entry.symbol}</h3>
      <strong className={entry.realized_paise < 0 ? 'learning-loss' : 'learning-gain'}>
        {rupees(entry.realized_paise, language)}
      </strong>
    </div>
    <p>{(entry.side === 'buy' ? (hi ? 'खरीद' : 'Long') : (hi ? 'बिक्री' : 'Short'))} · {date(entry.closed_at, language)}</p>
    {entry.auto_closed && <span className="learning-tag">{hi ? 'अपने-आप बंद' : 'Auto-closed'}</span>}
    {!editing && <>
      {entry.tags.length > 0 && <ul className="learning-tags">{entry.tags.map(tag =>
        <li className="learning-tag" key={tag}>{labels[tag][language]}</li>)}</ul>}
      {entry.notes && <p className="learning-notes">{entry.notes}</p>}
      <button type="button" aria-expanded={false} onClick={() => {
        setEditing(true); setNotes(entry.notes); setTags(entry.tags); setMessage('')
      }}>{hi ? 'नोट संपादित करें' : 'Edit reflection'}</button>
    </>}
    {editing && <form className="learning-editor" onSubmit={event => {
      event.preventDefault()
      setSaving(true)
      setMessage('')
      void save(notes, tags).then(() => {
        setEditing(false)
        setMessage(hi ? 'सहेजा गया।' : 'Reflection saved.')
      }).catch((error: unknown) => setMessage(error instanceof ApiError && error.status === 404
        ? (hi ? 'यह ट्रेड उपलब्ध नहीं है।' : 'This trade is no longer available.')
        : (hi ? 'सहेजा नहीं जा सका। फिर कोशिश करें।' : 'Could not save. Try again.')))
        .finally(() => setSaving(false))
    }}>
      <label>{hi ? 'आपने क्या सीखा?' : 'What did you learn?'}
        <textarea rows={3} maxLength={2000} value={notes} onChange={event => setNotes(event.target.value)} disabled={saving} />
      </label>
      <fieldset disabled={saving}>
        <legend>{hi ? 'गलती के टैग' : 'Mistake tags'}</legend>
        <div className="learning-choices">{mistakes.map(tag => <label key={tag}>
          <input type="checkbox" checked={tags.includes(tag)} onChange={event =>
            setTags(event.target.checked ? [...tags, tag] : tags.filter(value => value !== tag))} />
          {labels[tag][language]}
        </label>)}</div>
      </fieldset>
      <div className="learning-actions">
        <button disabled={saving} type="submit">{hi ? 'सहेजें' : 'Save reflection'}</button>
        <button disabled={saving} type="button" onClick={() => setEditing(false)}>{hi ? 'रद्द करें' : 'Cancel'}</button>
      </div>
    </form>}
    {message && <p role="status">{message}</p>}
  </li>
}

export default function TradeJournal({ request, language }: { request: MarketRequest; language: Language }) {
  const hi = language === 'hi'
  const [page, setPage] = useState<Page>()
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    void request<Page>('/journal', { signal: controller.signal }).then(setPage).catch(() => {
      if (!controller.signal.aborted) setFailed(true)
    })
    return () => controller.abort()
  }, [request, retry])
  useEffect(() => {
    void request('/usage/learning', { method: 'POST', body: { feature: 'journal' } }).catch(() => undefined)
  }, [request])

  async function loadMore(cursor: string) {
    setLoading(true)
    setFailed(false)
    try {
      const next = await request<Page>(`/journal?before=${encodeURIComponent(cursor)}`)
      setPage(previous => previous && { ...previous, entries: [...previous.entries, ...next.entries],
        next_cursor: next.next_cursor })
    } catch { setFailed(true) } finally { setLoading(false) }
  }

  return <section className="learning-panel" aria-label={hi ? 'ट्रेड जर्नल' : 'Trade journal'}>
    <h2>{hi ? 'ट्रेड जर्नल' : 'Trade journal'}</h2>
    {!page && !failed && <p role="status">{hi ? 'जर्नल लोड हो रहा है…' : 'Loading journal…'}</p>}
    {failed && <div className="learning-actions">
      <p role="alert">{hi ? 'जर्नल अभी उपलब्ध नहीं है।' : 'Could not load the journal.'}</p>
      {!page && <button onClick={() => { setFailed(false); setRetry(value => value + 1) }}>{hi ? 'फिर कोशिश करें' : 'Retry'}</button>}
    </div>}
    {page && <>
      {!page.entries.length && <p>{hi ? 'बंद किए गए ट्रेड यहाँ दिखेंगे।' : 'Closed trades appear here automatically.'}</p>}
      <ul className="learning-list">{page.entries.map(entry => <JournalEntry key={entry.id} entry={entry} language={language}
        save={async (notes, tags) => {
          const saved = await request<Entry>(`/journal/${entry.id}`, { method: 'PATCH', body: { notes, tags } })
          setPage(previous => previous && { ...previous,
            entries: previous.entries.map(item => item.id === saved.id ? saved : item) })
        }} />)}</ul>
      {page.next_cursor && <button disabled={loading} onClick={() => void loadMore(page.next_cursor!)}>
        {hi ? 'और ट्रेड' : 'Load more trades'}
      </button>}
      {page.insufficient_funds.length > 0 && <section>
        <h3>{hi ? 'हाल में रद्द हुए ऑर्डर' : 'Recent cancelled orders'}</h3>
        <ul>{page.insufficient_funds.map(row => <li key={row.id}>{row.symbol} · {date(row.updated_at, language)} ·
          {hi ? 'कम उपलब्ध बैलेंस के कारण ऑर्डर रद्द हुआ।' : 'Cancelled at execution because buying power was insufficient.'}
        </li>)}</ul>
      </section>}
    </>}
  </section>
}
