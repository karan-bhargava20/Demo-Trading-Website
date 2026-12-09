import { defineConfig } from '@playwright/test'

const browserName = process.env.PLAYWRIGHT_ENGINE === 'webkit' ? 'webkit' : 'chromium'
const port = Number(process.env.PLAYWRIGHT_PORT ?? 4173)
const baseURL = `http://127.0.0.1:${port}`

export default defineConfig({
  testDir: './tests',
  use: { baseURL, channel: process.env.PLAYWRIGHT_CHANNEL || undefined },
  projects: [
    { name: 'desktop', use: { browserName, viewport: { width: 1280, height: 800 } } },
    { name: 'mobile', use: { browserName, viewport: { width: 360, height: 800 }, isMobile: true, hasTouch: true } },
  ],
  webServer: {
    command: `node node_modules/vite/bin/vite.js --host 127.0.0.1 --port ${port} --strictPort`,
    url: baseURL,
    env: { VITE_GOOGLE_CLIENT_ID: 'mock-google-client.apps.googleusercontent.com', VITE_API_BASE: '' },
  },
})
