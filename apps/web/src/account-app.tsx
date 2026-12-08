import { useEffect, useRef, useState } from 'react'
import { accountRequest, ApiError, type Account, type Language, type Session } from './account-api'
import { ContactReport } from './contact-report'
import { GoogleSignIn, suspendGoogleAutoSignIn } from './google-signin'
import { DisclaimerText, Onboarding, rupees } from './onboarding'
import { copy } from './onboarding-copy'

const SESSION_HINT = 'riskfree-desk-session-seen'

function sessionSeen(): boolean {
  try { return localStorage.getItem(SESSION_HINT) === '1' } catch { return false }
}

function rememberSession(seen: boolean): void {
  try {
    if (seen) localStorage.setItem(SESSION_HINT, '1')
    else localStorage.removeItem(SESSION_HINT)
  } catch { /* Storage may be unavailable in private browsing. */ }
}

export function AccountApp() {
  const [user, setUser] = useState<Account | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [language, setLanguage] = useState<Language>('en')
  const [message, setMessage] = useState('')
  const [canPrompt, setCanPrompt] = useState(false)
  const token = useRef<string>()
  const requestPending = useRef(false)
  const t = copy[language]

  function accept(session: Session) {
    rememberSession(true)
    token.current = session.access_token
    setUser(session.user)
    if (session.user.age_bracket) setLanguage(session.user.language)
  }

  useEffect(() => {
    let alive = true
    void accountRequest<Session>('/auth/refresh', { method: 'POST' })
      .then((session) => { if (alive) accept(session) })
      .catch((error: unknown) => {
        if (alive && error instanceof ApiError && error.status === 401) setCanPrompt(sessionSeen())
      })
      .finally(() => { if (alive) setLoaded(true) })
    return () => { alive = false }
  }, [])

  useEffect(() => {
    document.documentElement.lang = language
  }, [language])

  useEffect(() => {
    if (!loaded) return
    const route = user?.onboarding_step === 4 ? '/dashboard' : user ? '/onboarding' : '/login'
    if (location.pathname !== route) history.replaceState(null, '', route)
  }, [loaded, user])

  async function run(action: () => Promise<void>) {
    if (requestPending.current) return
    requestPending.current = true
    setBusy(true)
    setMessage('')
    try {
      await action()
    } catch (error) {
      if (error instanceof ApiError && error.code === 'MINORS_DISABLED') {
        rememberSession(false)
        token.current = undefined
        setUser(null)
        setCanPrompt(false)
        suspendGoogleAutoSignIn()
        setMessage(t.blocked)
      } else if (error instanceof ApiError && error.status === 401 && user) {
        token.current = undefined
        setUser(null)
        setCanPrompt(false)
        setMessage(t.sessionExpired)
      } else if (error instanceof ApiError && error.code === 'GUARDIAN_EMAIL_EQUALS_ACCOUNT') {
        setMessage(language === 'hi' ? 'अभिभावक का अलग ईमेल पता दें।' : 'Enter a different email address for your parent or guardian.')
      } else if (error instanceof ApiError && error.status === 429) {
        setMessage(language === 'hi' ? 'कृपया दोबारा कोशिश करने से पहले कुछ मिनट प्रतीक्षा करें।' : 'Please wait a few minutes before trying again.')
      } else {
        setMessage(t.retry)
      }
    } finally {
      requestPending.current = false
      setBusy(false)
    }
  }

  function googleLogin(credential: string) {
    void run(async () => accept(await accountRequest<Session>('/auth/google', {
      method: 'POST', body: { credential },
    })))
  }

  function signOut() {
    void run(async () => {
      await accountRequest<void>('/auth/logout', { method: 'POST', token: token.current })
      rememberSession(false)
      suspendGoogleAutoSignIn()
      setCanPrompt(false)
      token.current = undefined
      setUser(null)
    })
  }

  function saveOnboarding(step: string, body: object) {
    void run(async () => {
      const save = () => accountRequest<Account>(`/onboarding/${step}`, {
        method: 'POST', body, token: token.current,
      })
      let next
      try {
        next = await save()
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) {
          next = await accountRequest<Account>('/me', { token: token.current })
        } else if (error instanceof ApiError && error.status === 401) {
          accept(await accountRequest<Session>('/auth/refresh', { method: 'POST' }))
          next = await save()
        } else {
          throw error
        }
      }
      setUser(next)
      if (next.age_bracket) setLanguage(next.language)
    })
  }

  function requestGuardian(parentEmail: string) {
    void run(async () => {
      await accountRequest<void>('/onboarding/guardian', {
        method: 'POST', body: { parent_email: parentEmail }, token: token.current,
      })
      setMessage(language === 'hi'
        ? 'ईमेल भेज दिया गया है। सहमति मिलने के बाद स्थिति जाँचें।'
        : 'Email sent. Check the status after your parent or guardian approves the request.')
    })
  }

  function checkConsent() {
    void run(async () => {
      const next = await accountRequest<Account>('/me', { token: token.current })
      setUser(next)
      if (next.consent_status === 'pending') {
        setMessage(language === 'hi' ? 'सहमति अभी बाकी है।' : 'Consent is still pending.')
      }
    })
  }

  return <main className="account-page">
    <header className="session-header">
      <h1>RiskFree Desk</h1>
      {user?.onboarding_step === 4 && <>
        <p className="nav-balance"><span>{t.balance}</span> {rupees(user.cash_paise, language)}</p>
        <button onClick={signOut} disabled={busy}>{t.logout}</button>
      </>}
    </header>
    {!user && <>
      <p>{t.pitch}</p>
      <label className="login-language">{t.language}
        <select value={language} onChange={(event) => setLanguage(event.target.value as Language)}>
          <option value="en">English</option>
          <option value="hi">हिन्दी</option>
        </select>
      </label>
      {loaded
        ? <GoogleSignIn language={language} onCredential={googleLogin} prompt={canPrompt} />
        : <p role="status">{t.waiting}</p>}
    </>}
    {user?.onboarding_step === 4 && <section className="wallet-summary">
      <p className="paper-tag">VIRTUAL PAPER</p>
      <h2>{t.welcome}, {user.display_name}</h2>
      <p>{user.ui_mode ? t[user.ui_mode] : t.simple}</p>
    </section>}
    {(!user || user.onboarding_step === 4) && <p role="status">{message}</p>}
    <footer className="account-footer">
      <details><summary>{t.notice}</summary><DisclaimerText /></details>
      <ContactReport />
    </footer>
    {user && user.onboarding_step < 4 && <Onboarding
      user={user} language={language} busy={busy} message={message}
      submit={saveOnboarding} signOut={signOut} requestGuardian={requestGuardian} checkConsent={checkConsent}
    />}
  </main>
}
