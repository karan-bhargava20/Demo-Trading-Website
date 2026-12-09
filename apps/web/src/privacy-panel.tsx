import { useEffect, useState } from 'react'
import { ApiError, type Language } from './account-api'
import { GoogleSignIn } from './google-signin'
import type { MarketRequest } from './market-data'

type ExportStatus = { id: string; status: 'pending' | 'ready'; requested_at: string; expires_at: string }
type Consent = { type: string; version: string; accepted_at: string }
const version = '2026-12-09'
const messages = {
  en: {
    title: 'My data', export: 'Request data export', pending: 'Preparing your export…', download: 'Download ZIP',
    expires: 'Export available until', delete: 'Delete account', confirm: 'I want to disable my account and start the 30-day deletion period.',
    verify: 'Verify with the Google account you used to sign in.', cancel: 'Cancel', notice: 'Acknowledge privacy notice',
    consent: 'Consent history', accepted: 'Privacy notice acknowledged.', failed: 'The privacy request failed. Please try again.',
    daily: 'You can request one export per day.', reauth: 'Verify again using the same Google account.',
  },
  hi: {
    title: 'मेरा डेटा', export: 'डेटा की प्रति माँगें', pending: 'आपके डेटा की प्रति बन रही है…', download: 'ZIP डाउनलोड करें',
    expires: 'प्रति इस समय तक उपलब्ध है', delete: 'खाता मिटाएँ', confirm: 'मैं खाता निष्क्रिय कर 30 दिनों की मिटाने की अवधि शुरू करना चाहता हूँ।',
    verify: 'जिस Google खाते से आपने साइन-इन किया था, उसी से पुष्टि करें।', cancel: 'रद्द करें', notice: 'गोपनीयता सूचना की पुष्टि करें',
    consent: 'सहमति का रिकॉर्ड', accepted: 'गोपनीयता सूचना की पुष्टि हुई।', failed: 'अनुरोध पूरा नहीं हुआ। फिर कोशिश करें।',
    daily: 'आप दिन में एक बार डेटा की प्रति माँग सकते हैं।', reauth: 'उसी Google खाते से फिर पुष्टि करें।',
  },
}

export default function PrivacyPanel({ request, language, deleted }: {
  request: MarketRequest; language: Language; deleted: () => void
}) {
  const text = messages[language]
  const [exportInfo, setExportInfo] = useState<ExportStatus | null>(null)
  const [consents, setConsents] = useState<Consent[]>([])
  const [action, setAction] = useState<'export' | 'delete'>()
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    void request<ExportStatus | null>('/me/export', { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setExportInfo(result) }).catch(() => undefined)
    void request<Consent[]>('/me/consents', { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setConsents(result) }).catch(() => undefined)
    return () => controller.abort()
  }, [request])

  useEffect(() => {
    if (exportInfo?.status !== 'pending') return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      void request<ExportStatus | null>('/me/export', { signal: controller.signal })
        .then(result => { if (!controller.signal.aborted) setExportInfo(result) })
        .catch(() => { if (!controller.signal.aborted) setStatus(text.failed) })
    }, 2500)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [exportInfo, request, text.failed])

  async function run(work: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setStatus('')
    try { await work() }
    catch (error) {
      setStatus(error instanceof ApiError && error.code === 'DAILY_EXPORT_LIMIT' ? text.daily
        : error instanceof ApiError && error.code === 'GOOGLE_REAUTH_REQUIRED' ? text.reauth : text.failed)
    } finally { setBusy(false) }
  }

  function reauthenticated(credential: string) {
    void run(async () => {
      if (action === 'export') {
        setExportInfo(await request<ExportStatus>('/me/export', { method: 'POST', body: { credential } }))
      } else if (action === 'delete' && confirm) {
        await request<void>('/me', { method: 'DELETE', body: { credential, confirm: true } })
        deleted()
      }
      setAction(undefined)
    })
  }

  function download() {
    if (!exportInfo) return
    void run(async () => {
      const blob = await request<Blob>(`/me/export/${exportInfo.id}/file`, { responseType: 'blob' })
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = 'riskfree-desk-export.zip'
      link.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    })
  }

  return <section className="privacy-panel" aria-labelledby="privacy-panel-title">
    <h2 id="privacy-panel-title">{text.title}</h2>
    <div className="privacy-actions">
      <button type="button" disabled={busy || exportInfo?.requested_at.slice(0, 10) === new Date().toISOString().slice(0, 10)}
        onClick={() => { setAction('export'); setConfirm(false) }}>{text.export}</button>
      <button type="button" disabled={busy} onClick={() => { setAction('delete'); setConfirm(false) }}>{text.delete}</button>
      {exportInfo?.status === 'ready' && <button type="button" disabled={busy} onClick={download}>{text.download}</button>}
    </div>
    {exportInfo?.status === 'ready' && <p>{text.expires} {new Date(exportInfo.expires_at).toLocaleString(language === 'hi' ? 'hi-IN' : 'en-IN')}</p>}
    {action === 'delete' && <label className="trading-ack"><input type="checkbox" checked={confirm} disabled={busy}
      onChange={event => setConfirm(event.target.checked)} /> {text.confirm}</label>}
    {action && <div className="privacy-actions">
      {(action === 'export' || confirm) && <div><p>{text.verify}</p>
        {busy ? <p aria-busy="true">…</p> : <GoogleSignIn language={language} prompt={false} onCredential={reauthenticated} />}
      </div>}
      <button type="button" disabled={busy} onClick={() => setAction(undefined)}>{text.cancel}</button>
    </div>}
    <details><summary>{text.consent}</summary>
      <ul>{consents.map(consent => <li key={`${consent.type}:${consent.version}`}>
        {consent.type} · {consent.version} · {new Date(consent.accepted_at).toLocaleDateString()}
      </li>)}</ul>
      {!consents.some(consent => consent.type === 'privacy' && consent.version === version) &&
        <button type="button" disabled={busy} onClick={() => void run(async () => {
          await request('/me/consents/privacy', { method: 'POST', body: { version } })
          setConsents(await request<Consent[]>('/me/consents'))
          setStatus(text.accepted)
        })}>{text.notice}</button>}
    </details>
    <p role="status">{status || (exportInfo?.status === 'pending' ? text.pending : '')}</p>
  </section>
}
