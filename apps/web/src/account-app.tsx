import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { accountRequest, ApiError, type Account, type Language, type Mode, type RequestOptions, type Session } from './account-api'
import { ContactReport } from './contact-report'
import { GoogleSignIn, suspendGoogleAutoSignIn } from './google-signin'
import { DisclaimerText, Onboarding, rupees } from './onboarding'
import { copy } from './onboarding-copy'

const SESSION_HINT = 'riskfree-desk-session-seen'
const MarketWorkspace = lazy(() => import('./market-workspace'))
const PrivacyPanel = lazy(() => import('./privacy-panel'))
type Equity = { equity_paise: number; available_paise: number; margin_used_paise: number }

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
  const [equity, setEquity] = useState<Equity>()
  const [privacyOpen, setPrivacyOpen] = useState(false)
  const [canRestore, setCanRestore] = useState(false)
  const [restoreAccount, setRestoreAccount] = useState(false)
  const token = useRef<string>()
  const refreshPending = useRef<Promise<string>>()
  const identityGeneration = useRef(0)
  const requestPending = useRef(false)
  const t = copy[language]

  const accept = useCallback((session: Session) => {
    rememberSession(true)
    token.current = session.access_token
    setUser(session.user)
    if (session.user.age_bracket) setLanguage(session.user.language)
  }, [])

  const getToken = useCallback(() => token.current, [])
  const renewToken = useCallback(() => {
    if (refreshPending.current) return refreshPending.current
    const generation = identityGeneration.current
    const pending = accountRequest<Session>('/auth/refresh', { method: 'POST' }).then(session => {
      if (identityGeneration.current !== generation) throw new ApiError(401, 'AUTH_REQUIRED')
      accept(session)
      return session.access_token
    }).catch((error: unknown) => {
      if (identityGeneration.current === generation && error instanceof ApiError && error.status === 401) {
        token.current = undefined
        setUser(null)
        setCanPrompt(sessionSeen())
      }
      throw error
    }).finally(() => { if (refreshPending.current === pending) refreshPending.current = undefined })
    refreshPending.current = pending
    return pending
  }, [accept])

  const authorized = useCallback(async <T,>(path: string, options?: RequestOptions): Promise<T> => {
    const sentToken = token.current
    try {
      return await accountRequest<T>(path, { ...options, token: sentToken })
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401 || options?.signal?.aborted || !token.current) throw error
      return accountRequest<T>(path, { ...options, token: token.current === sentToken ? await renewToken() : token.current })
    }
  }, [renewToken])

  const dashboardUser = user?.onboarding_step === 4 ? user.user_id : undefined
  useEffect(() => {
    setEquity(undefined)
    if (!dashboardUser) return
    const controller = new AbortController()
    function refreshEquity() {
      if (document.hidden) return
      void authorized<Equity>('/portfolio', { signal: controller.signal }).then(result => {
        if (!controller.signal.aborted) setEquity(result)
      }).catch(() => undefined)
    }
    refreshEquity()
    const timer = window.setInterval(refreshEquity, 20_000)
    document.addEventListener('visibilitychange', refreshEquity)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', refreshEquity)
      controller.abort()
    }
  }, [dashboardUser, authorized])

  useEffect(() => {
    let alive = true
    void accountRequest<Session>('/auth/refresh', { method: 'POST' })
      .then((session) => { if (alive) accept(session) })
      .catch((error: unknown) => {
        if (alive && error instanceof ApiError && error.status === 401) setCanPrompt(sessionSeen())
      })
      .finally(() => { if (alive) setLoaded(true) })
    return () => { alive = false }
  }, [accept])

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
      } else if (error instanceof ApiError && error.code === 'ACCOUNT_DELETION_PENDING') {
        setCanRestore(true)
        setMessage(language === 'hi' ? 'खाता मिटाने का अनुरोध लंबित है।' : 'Account deletion is pending.')
      } else if (error instanceof ApiError && error.code === 'ACCOUNT_RESTORE_UNAVAILABLE') {
        setRestoreAccount(false)
        setMessage(language === 'hi' ? 'इस खाते की बहाली उपलब्ध नहीं है।' : 'This account cannot be restored.')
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
    void run(async () => {
      accept(await accountRequest<Session>('/auth/google', {
        method: 'POST', body: restoreAccount ? { credential, restore: true } : { credential },
      }))
      setCanRestore(false)
      setRestoreAccount(false)
    })
  }

  function clearLocalAccount() {
    identityGeneration.current += 1
    rememberSession(false)
    suspendGoogleAutoSignIn()
    setCanPrompt(false)
    setPrivacyOpen(false)
    token.current = undefined
    setUser(null)
  }

  function accountDeleted() {
    clearLocalAccount()
    setCanRestore(true)
    setMessage(language === 'hi' ? 'खाता निष्क्रिय है। आप इसे 30 दिनों में बहाल कर सकते हैं।'
      : 'Your account is disabled. You can restore it within 30 days.')
  }

  function signOut() {
    void run(async () => {
      await accountRequest<void>('/auth/logout', { method: 'POST', token: token.current })
      clearLocalAccount()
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

  function changeMode(mode: Mode) {
    void run(async () => setUser(await authorized<Account>('/me', { method: 'PATCH', body: { ui_mode: mode } })))
  }

  return <main className={`account-page${dashboardUser ? ' dashboard-page' : ''}`}>
    <header className="session-header">
      <h1>RiskFree Desk</h1>
      {user?.onboarding_step === 4 && <>
        <span className="dashboard-user">{user.display_name}</span>
        <details className="nav-balance">
          <summary><span>{language === 'hi' ? 'इक्विटी' : 'Equity'}</span> {equity ? rupees(equity.equity_paise, language) : '—'}</summary>
          <div className="balance-detail">
            <p>Available funds {equity ? rupees(equity.available_paise, language) : '—'}</p>
            <p>Margin used {equity ? rupees(equity.margin_used_paise, language) : '—'}</p>
          </div>
        </details>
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
        ? <GoogleSignIn key={String(restoreAccount)} language={language} onCredential={googleLogin} prompt={canPrompt && !restoreAccount} />
        : <p role="status">{t.waiting}</p>}
      {canRestore && <label className="trading-ack"><input type="checkbox" checked={restoreAccount}
        onChange={event => setRestoreAccount(event.target.checked)} />
        {language === 'hi' ? 'Google से पुष्टि कर खाता बहाल करें' : 'Restore my account when I verify with Google'}</label>}
    </>}
    {user?.onboarding_step === 4 && <>
      <p className="paper-tag dashboard-paper">VIRTUAL PAPER</p>
      <Suspense fallback={<div className="app-loading" role="status">Loading markets…</div>}>
        <MarketWorkspace key={user.user_id} user={user} request={authorized} getToken={getToken}
          renewToken={renewToken} setMode={changeMode} />
      </Suspense>
    </>}
    {(!user || user.onboarding_step === 4) && <p role="status">{message}</p>}
    <footer className="account-footer">
      <details><summary>{t.notice}</summary><DisclaimerText /></details>
      <a href="/privacy.html">{language === 'hi' ? 'गोपनीयता सूचना' : 'Privacy notice'}</a>
      <a href="/glossary.html">{language === 'hi' ? 'ट्रेडिंग शब्दावली' : 'Trading glossary'}</a>
      {user?.onboarding_step === 4 && <button type="button" aria-expanded={privacyOpen}
        onClick={() => setPrivacyOpen(value => !value)}>{language === 'hi' ? 'मेरा डेटा' : 'My data'}</button>}
      <ContactReport />
    </footer>
    {user && privacyOpen && <Suspense fallback={<p role="status">{t.waiting}</p>}>
      <PrivacyPanel request={authorized} language={language} deleted={accountDeleted} />
    </Suspense>}
    {user && user.onboarding_step < 4 && <Onboarding
      user={user} language={language} busy={busy} message={message}
      submit={saveOnboarding} signOut={signOut} requestGuardian={requestGuardian} checkConsent={checkConsent}
    />}
  </main>
}
