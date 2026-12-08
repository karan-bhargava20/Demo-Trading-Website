import { createRoot } from 'react-dom/client'
import { useState, type FormEvent } from 'react'
import './styles.css'

function ContactReport() {
  const [status, setStatus] = useState('')
  const [pending, setPending] = useState(false)

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    setPending(true)
    setStatus('')
    try {
      const response = await fetch(`${import.meta.env.VITE_API_BASE ?? ''}/api/support`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          category: fields.get('category'),
          message: fields.get('message'),
          reply_email: fields.get('reply_email') || null,
        }),
      })
      if (!response.ok) throw new Error('Submission failed')
      form.reset()
      setStatus('Report sent.')
    } catch {
      setStatus('Could not send your report. Please try again later.')
    } finally {
      setPending(false)
    }
  }

  return (
    <details>
      <summary>Contact / Report</summary>
      <form onSubmit={submit}>
        <label>Category <input name="category" required maxLength={60} /></label>
        <label>Message <textarea name="message" required maxLength={2000} /></label>
        <label>Reply email (optional) <input name="reply_email" type="email" /></label>
        <button disabled={pending}>{pending ? 'Sending…' : 'Send report'}</button>
        <p role="status">{status}</p>
      </form>
    </details>
  )
}

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

const page = createRoot(root)
if (window.location.pathname === '/phase0-google') {
  void import('./phase0-google').then(({ Phase0Google }) => page.render(<Phase0Google />))
} else {
  page.render(
  <main>
    <h1>RiskFree Desk</h1>
    <p>Practise trading with virtual money.</p>
    <ContactReport />
  </main>,
  )
}
