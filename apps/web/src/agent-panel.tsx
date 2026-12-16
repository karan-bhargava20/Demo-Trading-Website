import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ApiError } from './account-api'
import type { MarketRequest, Period } from './market-data'
import './agent-panel.css'

export type AgentSettings = {
  enabled: boolean; voice: boolean; consent: boolean; version: string; chart_context?: boolean
}
type ChartContext = { symbol: string; timeframe: Period }
export type AgentAction = {
  type: 'action'; name: string; symbol?: string; timeframe?: string; chart_type?: string; indicator?: string
}
type Proposal = {
  type: 'proposal'; token: string; expires_at: string
  order: { symbol: string; side: string; product: string; type: string; quantity: string; limit_price?: string
    trigger_price?: string; stop_loss?: string; take_profit?: string }
  preview: { price: string; fees: { name: string; paise: number }[]; risk_pct: string | null
    requires_stop_ack: boolean; turnover_paise: number }
}
type Event = AgentAction | Proposal | { type: 'text'; text: string } | { type: 'error'; code: string } |
  { type: 'tip'; text: string } | { type: 'done' | 'reset' }
type Message = { text: string; role: 'you' | 'assistant' }

const supported = () => typeof MediaRecorder !== 'undefined' && Boolean(navigator.mediaDevices?.getUserMedia)
const money = (paise: number) => new Intl.NumberFormat('en-IN', {
  style: 'currency', currency: 'INR',
}).format(paise / 100)
const SILENCE = 'data:audio/wav;base64,UklGRiUAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQEAAACA'
const SPOKEN_CONFIRMATION = /^(?:yes[, ]+)?(?:please )?confirm(?: (?:it|(?:this|the)(?: paper)? order))?(?:,? please)?[.!?]*$/i
const messages: Record<string, string> = {
  AI_DISABLED: 'The assistant is unavailable.',
  VOICE_DISABLED: 'Voice is unavailable. You can still type.',
  IMAGE_DISABLED: 'Chart attachments are unavailable for this account. You can still type.',
  AI_QUOTA_REACHED: 'You have reached the current assistant limit. Please try again later.',
  AI_BUSY: 'Wait for the current reply to finish.',
  AUDIO_TOO_LONG: 'Keep the recording under 30 seconds.',
  AUDIO_TOO_SHORT: 'I didn’t catch that.',
  PRICE_UNAVAILABLE: 'A fresh server price is unavailable.',
  PROPOSAL_UNAVAILABLE: 'This proposal expired or was already confirmed. Ask for a new preview.',
  NO_STOP_ACK_REQUIRED: 'Acknowledge the absence of a protective stop to continue.',
  RISK_ACK_REQUIRED: 'Review and accept the updated risk to continue.',
  RISK_LIMIT_EXCEEDED: 'The proposed order exceeds the paper-trading risk cap.',
}

function label(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.retryAfter) return `The provider is cooling down. Try again in ${error.retryAfter} seconds.`
    return messages[error.code] ?? 'That request could not be completed. Please try again.'
  }
  return 'That request could not be completed. Please try again.'
}

async function* events(stream: ReadableStream<Uint8Array>): AsyncGenerator<Event> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      pending += decoder.decode(value, { stream: true })
      let boundary = pending.indexOf('\n\n')
      while (boundary >= 0) {
        const packet = pending.slice(0, boundary)
        pending = pending.slice(boundary + 2)
        if (packet.startsWith('data: ')) yield JSON.parse(packet.slice(6)) as Event
        boundary = pending.indexOf('\n\n')
      }
    }
  } finally {
    reader.releaseLock()
  }
}

function spokenReply(text: string): string {
  const clean = text.replace(/\s+/g, ' ').trim()
  const limit = 300
  if (clean.length <= limit) return clean
  const ending = ' See the full reply in chat.'
  const preview = clean.slice(0, limit - ending.length)
  const sentence = preview.match(/^.*[.!?](?=\s|$)/)?.[0]
  if (sentence) return sentence + ending
  const lastSpace = preview.lastIndexOf(' ')
  return preview.slice(0, lastSpace > 0 ? lastSpace : preview.length - 1) + '…' + ending
}

export default function AgentPanel({ request, settings, chartContext, snapshot, onAction }: {
  request: MarketRequest; settings: AgentSettings; snapshot: () => string | undefined;
  chartContext?: ChartContext;
  onAction: (event: AgentAction) => string | undefined;
}) {
  const [consented, setConsented] = useState(settings.consent)
  const [agreed, setAgreed] = useState(false)
  const [text, setText] = useState('')
  const [history, setHistory] = useState<Message[]>([])
  const [appliedActions, setAppliedActions] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [chart, setChart] = useState(false)
  const [proposal, setProposal] = useState<Proposal>()
  const [risk, setRisk] = useState(false)
  const [noStop, setNoStop] = useState(false)
  const [canRecord, setCanRecord] = useState(settings.voice && supported())
  const [recording, setRecording] = useState(false)
  const [heard, setHeard] = useState<string>()
  const [muted, setMuted] = useState(false)
  const [sttPaused, setSttPaused] = useState(false)
  const mute = useRef(false)
  const turn = useRef<AbortController>()
  const audio = useRef<HTMLAudioElement>()
  const recorder = useRef<MediaRecorder>()
  const input = useRef<MediaStream>()
  const timer = useRef<number>()
  const retryTimer = useRef<number>()
  const transcriptTimer = useRef<number>()
  const alive = useRef(true)
  const toSend = useRef('')
  const voiceStart = useRef<number>()
  const starting = useRef(false)
  const currentChart = useRef(chartContext)

  useLayoutEffect(() => {
    currentChart.current = chartContext
  }, [chartContext])

  function stopSound() {
    audio.current?.pause()
    if ('speechSynthesis' in window) window.speechSynthesis.cancel()
  }

  useEffect(() => {
    alive.current = true
    let permission: PermissionStatus | undefined
    const refreshPermission = () => setCanRecord(settings.voice && supported() && permission?.state !== 'denied')
    refreshPermission()
    if (settings.voice && navigator.permissions) {
      void navigator.permissions.query({ name: 'microphone' as PermissionName }).then(result => {
        if (!alive.current) return
        permission = result
        result.addEventListener('change', refreshPermission)
        refreshPermission()
      }).catch(() => {})
    }
    return () => {
      alive.current = false
      turn.current?.abort()
      input.current?.getTracks().forEach(track => track.stop())
      clearTimeout(timer.current)
      clearTimeout(retryTimer.current)
      clearTimeout(transcriptTimer.current)
      permission?.removeEventListener('change', refreshPermission)
      stopSound()
    }
  }, [settings.voice])

  async function readAloud(reply: string, signal: AbortSignal, started: number | undefined) {
    const text = spokenReply(reply)
    if (!text || signal.aborted || mute.current) return
    let playing = false
    const mark = () => {
      if (playing) return
      playing = true
      if (started === undefined) return
      const elapsed = Math.ceil(performance.now() - started)
      if (elapsed <= 180_000) void request('/agent/voice-timing', {
        method: 'POST', body: { elapsed_ms: Math.max(1, elapsed) }, signal,
      }).catch(() => {})
    }
    try {
      const blob = await request<Blob>('/tts', { method: 'POST', body: { text }, responseType: 'blob', signal })
      if (signal.aborted || mute.current) return
      const player = audio.current ?? new Audio()
      audio.current = player
      const url = URL.createObjectURL(blob)
      try {
        player.src = url
        await new Promise<void>((resolve, reject) => {
          const cleanup = () => {
            signal.removeEventListener('abort', finish)
            player.onended = null
            player.onerror = null
            player.onpause = null
            player.onplaying = null
          }
          const finish = () => {
            cleanup()
            resolve()
          }
          player.onended = finish
          player.onpause = finish
          player.onplaying = mark
          player.onerror = () => { cleanup(); reject(new Error('Audio unavailable')) }
          signal.addEventListener('abort', finish, { once: true })
          void player.play().catch(error => {
            cleanup()
            reject(error)
          })
        })
      } finally {
        URL.revokeObjectURL(url)
      }
    } catch {
      if (!playing && !signal.aborted && !mute.current && 'speechSynthesis' in window) {
        const fallback = new SpeechSynthesisUtterance(text)
        fallback.lang = 'en-US'
        fallback.onstart = mark
        window.speechSynthesis.speak(fallback)
      }
    }
  }

  async function send(content: string, voice = false) {
    const clean = content.trim()
    if (!clean) return
    if (voice && proposal && SPOKEN_CONFIRMATION.test(clean)) {
      clearTimeout(transcriptTimer.current)
      setHeard(undefined)
      setStatus('Review the proposal and tap Confirm paper order to place it.')
      return
    }
    const chartData = chart ? snapshot() : undefined
    if (chart && !chartData) { setStatus('Load a chart before attaching a snapshot.'); return }
    const started = voice ? voiceStart.current : undefined
    clearTimeout(transcriptTimer.current)
    turn.current?.abort()
    stopSound()
    const controller = new AbortController()
    turn.current = controller
    setHeard(undefined)
    setText('')
    setStatus('')
    setProposal(undefined)
    setAppliedActions([])
    setBusy(true)
    setHistory(previous => [...previous, { role: 'you' as const, text: clean }].slice(-20))
    let reply = ''
    try {
      const payload = {
        text: clean, voice, continuing: history.length > 0, chart: chartData,
        chart_context: settings.chart_context ? currentChart.current : undefined,
      }
      setChart(false)
      const stream = await request<ReadableStream<Uint8Array>>('/agent/chat', {
        method: 'POST', responseType: 'stream', body: payload, signal: controller.signal,
      })
      for await (const event of events(stream)) {
        if (controller.signal.aborted) break
        if (event.type === 'text') {
          const first = reply.length === 0
          reply += event.text
          setHistory(previous => [...(first ? previous : previous.slice(0, -1)), {
            role: 'assistant' as const, text: reply,
          }].slice(-20))
        } else if (event.type === 'proposal') {
          setRisk(false)
          setNoStop(false)
          setProposal(event)
        } else if (event.type === 'action') {
          const applied = onAction(event)
          if (applied) setAppliedActions(current => [...new Set([...current, applied])])
        } else if (event.type === 'error') setStatus(messages[event.code] ?? 'The assistant is resting. Try again later.')
        else if (event.type === 'reset') setStatus('The previous conversation expired. Started a fresh conversation.')
        else if (event.type === 'tip') setStatus(event.text)
      }
      if (voice && reply && !mute.current) void readAloud(reply, controller.signal, started)
    } catch (error) {
      if (!controller.signal.aborted) setStatus(label(error))
    } finally {
      if (turn.current === controller && alive.current) setBusy(false)
    }
  }

  async function transcribe(blob: Blob) {
    if (!alive.current || blob.size === 0) return
    voiceStart.current = performance.now()
    const controller = new AbortController()
    turn.current = controller
    setBusy(true)
    const form = new FormData()
    form.append('file', blob, blob.type.startsWith('audio/mp4') ? 'recording.mp4' : 'recording.webm')
    try {
      const transcript = await request<{ text: string }>('/voice/stt', {
        method: 'POST', body: form, signal: controller.signal,
      })
      if (controller.signal.aborted) return
      if (!transcript.text.trim()) { setStatus('I didn’t catch that. Try again or type your message.'); return }
      toSend.current = transcript.text
      setHeard(transcript.text)
      transcriptTimer.current = window.setTimeout(() => { void send(toSend.current, true) }, 1500)
    } catch (error) {
      if (controller.signal.aborted) return
      setStatus(label(error))
      if (error instanceof ApiError && error.status === 429 && error.retryAfter) {
        setSttPaused(true)
        retryTimer.current = window.setTimeout(() => setSttPaused(false), Math.min(error.retryAfter * 1000, 2_147_483_647))
      }
    } finally {
      if (turn.current === controller && alive.current) setBusy(false)
    }
  }

  async function toggleRecording() {
    if (recorder.current?.state === 'recording') {
      recorder.current.stop()
      return
    }
    if (starting.current) return
    starting.current = true
    clearTimeout(transcriptTimer.current)
    setHeard(undefined)
    turn.current?.abort()
    stopSound()
    setBusy(false)
    setStatus('')
    const player = audio.current ?? new Audio()
    audio.current = player
    player.src = SILENCE
    void player.play().catch(() => {})
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1 } })
      if (!alive.current) { stream.getTracks().forEach(track => track.stop()); return }
      input.current = stream
      const mimeType = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']
        .find(value => MediaRecorder.isTypeSupported(value))
      if (!mimeType) throw new Error('Recording format unsupported')
      const machine = new MediaRecorder(stream, { mimeType })
      recorder.current = machine
      const chunks: Blob[] = []
      const started = performance.now()
      machine.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
      machine.onstop = () => {
        clearTimeout(timer.current)
        stream.getTracks().forEach(track => track.stop())
        if (!alive.current) return
        setRecording(false)
        if (performance.now() - started < 400) setStatus('I didn’t catch that.')
        else void transcribe(new Blob(chunks, { type: machine.mimeType }))
      }
      machine.start()
      setRecording(true)
      timer.current = window.setTimeout(() => { if (machine.state === 'recording') machine.stop() }, 29_800)
    } catch {
      input.current?.getTracks().forEach(track => track.stop())
      setCanRecord(false)
      setStatus('Microphone unavailable. You can still type.')
    } finally {
      starting.current = false
    }
  }

  async function confirm() {
    if (!proposal) return
    setBusy(true)
    try {
      const result = await request<{ status: string; fill?: { price: string } }>('/agent/confirm', {
        method: 'POST', body: { token: proposal.token, risk_ack: risk, no_stop_ack: noStop },
      })
      setStatus(result.fill ? `Paper order filled at ${result.fill.price}.` : `Paper order ${result.status}.`)
      setProposal(undefined)
    } catch (error) {
      setStatus(label(error))
    } finally {
      setBusy(false)
    }
  }

  const requiresRisk = proposal && Number(proposal.preview.risk_pct) > 1
  return <section className="agent-panel" aria-label="Paper trading assistant">
    <h3>Assistant</h3>
    <p>Built with Llama</p>
    {!consented ? <form onSubmit={event => {
      event.preventDefault()
      if (agreed) void request('/agent/consent', { method: 'POST' }).then(() => setConsented(true)).catch(error => setStatus(label(error)))
    }}>
      <p>Cloudflare Workers AI processes chat and attached chart snapshots using Qwen and Llama.
        If you use voice, Groq receives the recording for translation, and Fish Audio receives reply text via OpenRouter
        and may retain it for model improvement.
        Keep personal details out of messages and recordings.</p>
      <label><input type="checkbox" checked={agreed} onChange={event => setAgreed(event.target.checked)} /> I agree to third-party AI processing</label>
      <button type="submit" disabled={!agreed}>Continue</button>
    </form> : <>
      {history.length > 0 && <ol className="agent-messages" aria-label="Conversation" aria-live="polite">
        {history.map((message, index) => <li key={index}><strong>{message.role === 'you' ? 'You' : 'Assistant'}</strong>
          <p>{message.text}</p></li>)}
      </ol>}
      {appliedActions.length > 0 && <ul className="agent-applied-actions" aria-label="Applied chart changes" aria-live="polite">
        {appliedActions.map(action => <li key={action}>{action}</li>)}
      </ul>}
      {heard !== undefined && <label>I heard:
        <input value={heard} onChange={event => {
          clearTimeout(transcriptTimer.current)
          toSend.current = event.target.value
          setHeard(event.target.value)
        }} />
        <button type="button" disabled={!heard.trim()} onClick={() => { void send(heard, true) }}>Send transcript</button>
      </label>}
      <form onSubmit={event => { event.preventDefault(); void send(text) }}>
        <label>Your message<textarea maxLength={4000} rows={2} value={text} onChange={event => setText(event.target.value)} /></label>
        <div className="agent-actions">
          <button type="submit" disabled={busy || !text.trim()}>Send</button>
          <button type="button" aria-pressed={chart} onClick={() => setChart(!chart)}>Attach chart</button>
          {canRecord && !sttPaused && <button type="button" aria-pressed={recording} onClick={() => { void toggleRecording() }}>
            {recording ? 'Stop recording' : 'Record voice'}
          </button>}
          {canRecord && <button type="button" aria-pressed={muted} onClick={() => {
            mute.current = !muted
            setMuted(!muted)
            if (!muted) stopSound()
          }}>Mute voice</button>}
        </div>
      </form>
      {proposal && <section aria-label="Confirm paper order" className="agent-proposal">
        <strong>{proposal.order.side.toUpperCase()} {proposal.order.quantity} {proposal.order.symbol}</strong>
        <p>{proposal.order.product} · {proposal.order.type} · Server price {proposal.preview.price}</p>
        {proposal.order.limit_price && <p>Limit {proposal.order.limit_price}</p>}
        {proposal.order.trigger_price && <p>Trigger {proposal.order.trigger_price}</p>}
        {proposal.order.stop_loss && <p>Stop {proposal.order.stop_loss}</p>}
        {proposal.order.take_profit && <p>Target {proposal.order.take_profit}</p>}
        <p>Risk {proposal.preview.risk_pct ? `${proposal.preview.risk_pct}%` : 'unavailable without a stop'} · Turnover {money(proposal.preview.turnover_paise)}</p>
        <ul>{proposal.preview.fees.map(fee => <li key={fee.name}>{fee.name} {money(fee.paise)}</li>)}</ul>
        {requiresRisk && <label><input type="checkbox" checked={risk} onChange={event => setRisk(event.target.checked)} /> I accept the stated risk</label>}
        {proposal.preview.requires_stop_ack && <label><input type="checkbox" checked={noStop} onChange={event => setNoStop(event.target.checked)} /> I understand this order has no protective stop</label>}
        <p>Expires at {new Date(proposal.expires_at).toLocaleTimeString()}</p>
        <button type="button" disabled={busy || Boolean(requiresRisk && !risk) || (proposal.preview.requires_stop_ack && !noStop)}
          onClick={() => { void confirm() }}>Confirm paper order</button>
      </section>}
    </>}
    {(status || busy) && <p role="status">{status || 'Working…'}</p>}
  </section>
}
