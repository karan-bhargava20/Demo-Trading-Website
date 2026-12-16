export type Language = 'en' | 'hi'
export type Mode = 'simple' | 'advanced'

export interface Account {
  user_id: string
  wallet_id: string
  display_name: string
  avatar_url: string | null
  language: Language
  ui_mode: Mode | null
  experience: string | null
  age_bracket: string | null
  is_minor: boolean
  consent_status: 'n/a' | 'pending' | 'active' | 'revoked'
  onboarding_step: 1 | 2 | 3 | 4
  disclaimer_version: string
  cash_paise: number
}

export interface Session {
  access_token: string
  expires_in: number
  user: Account
}

export class ApiError extends Error {
  constructor(public status: number, public code: string, public retryAfter?: number) {
    super(code)
  }
}

export type RequestOptions = {
  method?: string; body?: object; token?: string; signal?: AbortSignal; idempotencyKey?: string; responseType?: 'blob' | 'stream'
}

export async function accountRequest<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const headers = new Headers()
  const multipart = options.body instanceof FormData
  if (options.body && !multipart) headers.set('Content-Type', 'application/json')
  if (options.token) headers.set('Authorization', `Bearer ${options.token}`)
  if (options.idempotencyKey) headers.set('Idempotency-Key', options.idempotencyKey)
  const cookieRoute = path === '/auth/google' || path === '/auth/refresh' || path === '/auth/logout'
    || (path === '/me' && options.method === 'DELETE')
  const base = cookieRoute && import.meta.env.PROD ? '' : (import.meta.env.VITE_API_BASE ?? '').replace(/\/$/, '')
  const response = await fetch(`${base}/api${path}`, {
    method: options.method ?? 'GET',
    credentials: 'include',
    headers,
    body: multipart ? options.body as FormData : options.body ? JSON.stringify(options.body) : undefined,
    cache: 'no-store',
    signal: options.signal,
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    const retry = response.headers.get('Retry-After')
    throw new ApiError(response.status, typeof error.detail === 'string' ? error.detail : 'REQUEST_FAILED',
                       retry && /^\d+$/.test(retry) ? Number(retry) : undefined)
  }
  if (response.status === 204) return undefined as T
  if (options.responseType === 'blob') return response.blob() as Promise<T>
  if (options.responseType === 'stream') return response.body as T
  return response.json() as Promise<T>
}

export async function sessionRequest<T>(
  path: '/auth/google' | '/auth/refresh' | '/auth/logout',
  options?: Omit<RequestOptions, 'method'>,
): Promise<T> {
  const send = () => accountRequest<T>(path, { ...options, method: 'POST' })
  // Tabs on this origin share the rotating cookie.
  return navigator.locks ? await navigator.locks.request('riskfree-desk-session', send) : send()
}
