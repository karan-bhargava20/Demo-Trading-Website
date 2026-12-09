import { createRoot } from 'react-dom/client'
import { AccountApp } from './account-app'
import './styles.css'

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

const page = createRoot(root)
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => void navigator.serviceWorker.register('/sw.js').catch(() => undefined))
}
if (window.location.pathname === '/phase0-google') {
  void import('./phase0-google').then(({ Phase0Google }) => page.render(<Phase0Google />))
} else if (window.location.pathname === '/guardian-consent') {
  const token = window.location.hash.slice(1)
  history.replaceState(null, '', location.pathname)
  void import('./guardian-consent').then(({ GuardianConsent }) => page.render(<GuardianConsent token={token} />))
} else {
  page.render(<AccountApp />)
}
