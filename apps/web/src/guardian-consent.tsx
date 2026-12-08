import { useState, type FormEvent } from 'react'
import { accountRequest, ApiError } from './account-api'
import { DisclaimerText } from './onboarding'

export function GuardianConsent({ token }: { token: string }) {
  const [approved, setApproved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState<'ready' | 'submitted' | 'invalid' | 'retry'>(
    /^[A-Za-z0-9_-]{43}$/.test(token) ? 'ready' : 'invalid',
  )

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!approved || busy) return
    setBusy(true)
    try {
      await accountRequest<void>('/onboarding/guardian/confirm', {
        method: 'POST', body: { token, approved },
      })
      setStatus('submitted')
    } catch (error) {
      setStatus(error instanceof ApiError && [400, 403].includes(error.status) ? 'invalid' : 'retry')
    } finally {
      setBusy(false)
    }
  }

  return <main className="account-page">
    <h1>Parent or guardian consent</h1>
    {(status === 'ready' || status === 'retry') && <>
      <p>RiskFree Desk is a simulator. A minor uses virtual funds in Simple mode, with delivery equities only.</p>
      <p lang="hi">RiskFree Desk एक सिमुलेटर है। नाबालिग केवल सरल मोड में आभासी धन और डिलीवरी शेयरों का उपयोग कर सकते हैं।</p>
      <DisclaimerText />
      <form onSubmit={(event) => void submit(event)}>
        <label>
          <input type="checkbox" checked={approved} onChange={(event) => setApproved(event.target.checked)} required />
          I am this user’s parent or legal guardian. I give permission for them to use RiskFree Desk.
          <span lang="hi"> मैं इस उपयोगकर्ता का अभिभावक हूँ और उन्हें RiskFree Desk इस्तेमाल करने की अनुमति देता हूँ।</span>
        </label>
        <button className="primary-action" disabled={!approved || busy}>Confirm consent / सहमति दें</button>
      </form>
    </>}
    {status === 'retry' && <p role="status">Couldn’t confirm consent. Please try again.</p>}
    {status === 'submitted' && <p role="status">Consent confirmed. The user can continue onboarding.</p>}
    {status === 'invalid' && <p role="status">This link is unavailable. Ask the user to request a new link if they still need consent.</p>}
  </main>
}
