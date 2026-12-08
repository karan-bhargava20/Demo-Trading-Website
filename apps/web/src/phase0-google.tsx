import { useEffect, useRef, useState } from 'react'

interface GoogleIdentity {
  initialize(options: { client_id: string; callback: (result: { credential: string }) => void }): void
  renderButton(target: HTMLElement, options: { type: 'standard' }): void
}

export function Phase0Google() {
  const target = useRef<HTMLDivElement>(null)
  const [status, setStatus] = useState('Loading Google sign-in…')

  useEffect(() => {
    const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID
    const apiBase = import.meta.env.VITE_API_BASE
    if (!clientId || apiBase !== 'https://riskfree-desk-api.onrender.com') {
      setStatus('Check the Google client ID and staging API origin in the Pages build settings.')
      return
    }
    const script = document.createElement('script')
    script.src = 'https://accounts.google.com/gsi/client'
    script.async = true
    script.onerror = () => setStatus('Could not load Google sign-in.')
    script.onload = () => {
      const identity = (window as Window & {
        google?: { accounts: { id: GoogleIdentity } }
      }).google?.accounts.id
      if (!identity || !target.current) {
        setStatus('Google sign-in could not start.')
        return
      }
      identity.initialize({
        client_id: clientId,
        callback: async ({ credential }) => {
          setStatus('Verifying…')
          try {
            const response = await fetch(`${apiBase}/api/phase0/google-verify`, {
              method: 'POST',
              headers: { 'Content-Type': 'text/plain' },
              body: credential,
              cache: 'no-store',
            })
            const verified = response.ok && (await response.json()).status === 'verified'
            setStatus(verified ? 'Google ID token verified.' : `Verification failed (HTTP ${response.status}).`)
          } catch {
            setStatus('Could not reach the verification endpoint.')
          }
        },
      })
      identity.renderButton(target.current, { type: 'standard' })
      setStatus('')
    }
    document.head.append(script)
    return () => script.remove()
  }, [])

  return <main>
    <h1>Phase 0 Google verification</h1>
    <div ref={target} />
    <p role="status">{status}</p>
  </main>
}
