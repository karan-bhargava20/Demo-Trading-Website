import { createRoot } from 'react-dom/client'
import './styles.css'

const root = document.getElementById('root')
if (!root) throw new Error('Missing application root')

createRoot(root).render(
  <main>
    <h1>RiskFree Desk</h1>
    <p>Practise trading with virtual money.</p>
  </main>,
)
