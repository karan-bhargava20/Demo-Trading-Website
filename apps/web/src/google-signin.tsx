import { useEffect, useRef, useState } from 'react'

type GoogleIdentity = {
  initialize(options: { client_id: string; callback: (result: { credential: string }) => void }): void
  renderButton(element: HTMLElement, options: { type: 'standard'; size: 'large'; locale: string }): void
  prompt(): void
  cancel(): void
  disableAutoSelect(): void
}

function googleIdentity() {
  return (window as Window & { google?: { accounts: { id: GoogleIdentity } } }).google?.accounts.id
}

let loading: Promise<GoogleIdentity> | undefined
let autoPrompted = false

function loadGoogle(): Promise<GoogleIdentity> {
  if (!loading) {
    loading = new Promise<GoogleIdentity>((resolve, reject) => {
      const identity = googleIdentity()
      if (identity) {
        resolve(identity)
        return
      }
      const script = document.createElement('script')
      script.src = 'https://accounts.google.com/gsi/client'
      script.async = true
      script.onload = () => {
        const api = googleIdentity()
        if (api) resolve(api)
        else reject(new Error('Google sign-in unavailable'))
      }
      script.onerror = () => {
        script.remove()
        reject(new Error('Google sign-in unavailable'))
      }
      document.head.append(script)
    }).catch((error: unknown) => {
      loading = undefined
      throw error
    })
  }
  return loading
}

export function suspendGoogleAutoSignIn() {
  googleIdentity()?.cancel()
  googleIdentity()?.disableAutoSelect()
  autoPrompted = true
}

export function GoogleSignIn({
  onCredential, language, prompt,
}: {
  onCredential: (credential: string) => void
  language: string
  prompt: boolean
}) {
  const element = useRef<HTMLDivElement>(null)
  const handler = useRef(onCredential)
  const [error, setError] = useState(false)
  handler.current = onCredential

  useEffect(() => {
    const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID
    if (!clientId) {
      setError(true)
      return
    }
    let alive = true
    const target = element.current
    void loadGoogle().then((identity) => {
      if (!alive || !target) return
      identity.initialize({
        client_id: clientId,
        callback: ({ credential }) => {
          if (alive && credential) handler.current(credential)
        },
      })
      target.replaceChildren()
      identity.renderButton(target, { type: 'standard', size: 'large', locale: language })
      if (prompt && !autoPrompted) {
        autoPrompted = true
        identity.prompt()
      }
    }).catch(() => {
      if (alive) setError(true)
    })
    return () => {
      alive = false
      googleIdentity()?.cancel()
    }
  }, [language, prompt])

  return <div className="google-sign-in">
    <div ref={element} />
    {error && <p role="status">{language === 'hi' ? 'Google साइन-इन उपलब्ध नहीं है।' : 'Google sign-in is unavailable.'}</p>}
  </div>
}
