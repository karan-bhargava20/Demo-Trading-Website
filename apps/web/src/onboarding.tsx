import { useEffect, useRef, useState, type FormEvent } from 'react'
import { type Account, type Language, type Mode } from './account-api'
import { ContactReport } from './contact-report'
import { ageOptions, copy, experienceOptions, notice } from './onboarding-copy'

export function DisclaimerText() {
  return <div className="disclaimer-text">
    <p lang="en">{notice.en}</p>
    <p lang="hi">{notice.hi}</p>
  </div>
}

export function rupees(paise: number, language: Language) {
  return new Intl.NumberFormat(language === 'hi' ? 'hi-IN' : 'en-IN', {
    style: 'currency', currency: 'INR', maximumFractionDigits: 2, minimumFractionDigits: 0,
  }).format(paise / 100)
}

export function Onboarding({
  user, language, busy, message, submit, signOut, requestGuardian, checkConsent,
}: {
  user: Account
  language: Language
  busy: boolean
  message: string
  submit: (step: string, body: object) => void
  signOut: () => void
  requestGuardian: (parentEmail: string) => void
  checkConsent: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const [mode, selectMode] = useState<Mode | ''>(user.ui_mode ?? '')
  const t = copy[language]
  const step = user.onboarding_step

  useEffect(() => {
    const modal = dialog.current
    if (modal && !modal.open) modal.showModal()
    return () => modal?.close()
  }, [])

  useEffect(() => heading.current?.focus(), [step])

  function submitAnswers(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    submit('answers', {
      experience: data.get('experience'),
      language: data.get('language'),
      age_bracket: data.get('age_bracket'),
    })
  }

  return <dialog
    ref={dialog} className="onboarding-modal" aria-labelledby="onboarding-title"
    onCancel={(event) => event.preventDefault()}
  >
    <header className="session-header">
      <span>{t.step} {step} / 3</span>
      <button type="button" onClick={signOut} disabled={busy}>{t.logout}</button>
    </header>
    {step === 1 && <>
      <h2 id="onboarding-title" tabIndex={-1} ref={heading}>{t.important}</h2>
      <DisclaimerText />
      <ContactReport />
      <button type="button" className="primary-action" disabled={busy}
        onClick={() => submit('disclaimer', { version: user.disclaimer_version })}>
        {busy ? t.saving : t.agree}
      </button>
    </>}
    {step === 2 && user.is_minor && user.consent_status === 'pending' && <>
      <h2 id="onboarding-title" tabIndex={-1} ref={heading}>
        {language === 'hi' ? 'अभिभावक की सहमति आवश्यक है' : 'Parent or guardian consent required'}
      </h2>
      <p>{language === 'hi'
        ? 'जारी रखने के लिए अपने अभिभावक को सहमति का लिंक भेजें।'
        : 'Send your parent or guardian a consent link to continue.'}</p>
      <form onSubmit={(event) => {
        event.preventDefault()
        const address = new FormData(event.currentTarget).get('parent_email')
        if (typeof address === 'string') {
          requestGuardian(address)
          event.currentTarget.reset()
        }
      }}>
        <label>{language === 'hi' ? 'अभिभावक का ईमेल' : 'Parent or guardian email'}
          <input name="parent_email" type="email" maxLength={254} required />
        </label>
        <button className="primary-action" disabled={busy}>
          {language === 'hi' ? 'सहमति लिंक भेजें' : 'Send consent link'}
        </button>
      </form>
      <button type="button" onClick={checkConsent} disabled={busy}>
        {language === 'hi' ? 'स्थिति जाँचें' : 'Check consent status'}
      </button>
    </>}
    {step === 2 && !user.is_minor && <>
      <h2 id="onboarding-title" tabIndex={-1} ref={heading}>{t.welcome}, {user.display_name}</h2>
      <p>{t.ready}</p>
      <form onSubmit={submitAnswers}>
        <label>{t.experience}
          <select name="experience" defaultValue={user.experience ?? ''} required>
            <option value="" disabled>{t.choose}</option>
            {experienceOptions.map(([key, en, hi]) => <option key={key} value={key}>{language === 'hi' ? hi : en}</option>)}
          </select>
        </label>
        <label>{t.language}
          <select name="language" defaultValue={language}>
            <option value="en">English</option>
            <option value="hi">हिन्दी</option>
          </select>
        </label>
        <label>{t.age}
          <select name="age_bracket" defaultValue="" required>
            <option value="" disabled>{t.choose}</option>
            {ageOptions.map(([key, en, hi]) => <option key={key} value={key}>{language === 'hi' ? hi : en}</option>)}
          </select>
        </label>
        <button className="primary-action" disabled={busy}>{busy ? t.saving : t.continue}</button>
      </form>
    </>}
    {step === 3 && <>
      <p className="paper-tag">VIRTUAL PAPER</p>
      <h2 id="onboarding-title" tabIndex={-1} ref={heading}>{t.mode}</h2>
      <p className="balance">{rupees(user.cash_paise, language)}</p>
      <form onSubmit={(event) => { event.preventDefault(); if (mode) submit('mode', { ui_mode: mode }) }}>
        <fieldset className="mode-options" aria-label={t.mode}>
          {(['simple', 'advanced'] as const).filter((choice) => !user.is_minor || choice === 'simple').map((choice) => (
            <label className={`mode-card ${choice === mode ? 'selected' : ''}`} key={choice}>
              <input type="radio" name="mode" value={choice}
                checked={mode === choice} onChange={() => selectMode(choice)} />
              <span><strong>{t[choice]}</strong><br />{choice === 'simple' ? t.simpleInfo : t.advancedInfo}</span>
              {choice === mode && <span aria-hidden="true">✓</span>}
            </label>
          ))}
        </fieldset>
        <button className="primary-action" disabled={busy || !mode}>{busy ? t.saving : t.start}</button>
      </form>
    </>}
    {step > 1 && <details><summary>{t.notice}</summary><DisclaimerText /></details>}
    <p role="status">{message}</p>
  </dialog>
}
