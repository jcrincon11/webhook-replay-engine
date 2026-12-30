import { useCallback, useEffect, useRef, useState } from 'react'

export type Status = 'queued' | 'delivering' | 'delivered' | 'dlq' | 'duplicate' | 'discarded'
export type Behavior = 'healthy' | 'down' | 'slow' | 'rate_limited'
export type Endpoint = {
  id: string; name: string; url: string; behavior: Behavior; paused: boolean
  rate_per_second: number; waiting: number; recoverable: number
}
export type Source = { id: string; name: string; event_type: string; secret: string; endpoint: Endpoint }
export type EventRow = {
  id: string; seq: number; external_event_id: string; source: string; status: Status; attempt_count: number
  cycle_attempts: number; error_class: 'transient' | 'permanent' | null; error_type: string | null
  payload_mismatch: boolean; revision_no: number; replayed: boolean; next_attempt_at: string | null; created_at: string
}
export type Attempt = {
  id: number; attempt_no: number; revision_no: number; replay_job_id: string | null; target_url: string
  http_status: number | null; latency_ms: number; outcome: string; error_type: string | null
  request_headers: Record<string, string>; response_excerpt: string; attempted_at: string
}
export type EventDetail = EventRow & {
  body: string; headers: Record<string, string>; endpoint: string; duplicate_of: string | null
  attempts: Attempt[]; revisions: { revision_no: number; body: string; reason: string; created_at: string }[]
}
export type Metrics = {
  received: number; queued: number; delivered: number; dlq: number; duplicates: number; discarded: number
  rejected: number; attempts: number; p95_ms: number | null; delivery_rate: number | null
}
export type Job = {
  id: string; filter_query: Record<string, string>; dry_run: boolean; total_matched: number
  succeeded: number; failed: number; created_at: string
}
export type AuditEntry = {
  id: number; action: string; event_id: string | null; external_event_id: string | null
  detail: Record<string, unknown>; created_at: string
}
export type Rejection = { id: number; source: string; reason: string; created_at: string }
export type DryRun = { total_matched: number; likely_to_fail: number; checks: { name: string; ok: boolean; endpoint: string }[] }

export const BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '')
const KEY = 'wre-token'

// Dentro de un iframe el navegador puede bloquear localStorage; entonces la sesión vive en memoria.
const store = {
  get: () => { try { return localStorage.getItem(KEY) } catch { return null } },
  set: (v: string) => { try { localStorage.setItem(KEY, v) } catch { /* solo memoria */ } },
}

export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string) { super(code) }
}

let token = store.get()
let creating: Promise<void> | null = null

function newWorkspace() {
  creating ??= (async () => {
    const r = await fetch(`${BASE}/api/workspaces`, { method: 'POST' })
    if (!r.ok) throw await toError(r)
    token = (await r.json()).token
    store.set(token!)
  })().finally(() => { creating = null })
  return creating
}

async function toError(r: Response) {
  const detail = await r.json().then((b) => b.detail, () => null)
  return new ApiError(r.status, typeof detail === 'string' ? detail : `http_${r.status}`)
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  if (!token) await newWorkspace()
  const used = token
  const send = () => fetch(BASE + path, {
    ...init, headers: { authorization: `Bearer ${token}`, ...(init.body ? { 'content-type': 'application/json' } : {}) },
  })
  let r = await send()
  if (r.status === 401) { // el espacio venció: se abre otro
    if (token === used) await newWorkspace()
    r = await send()
  }
  if (!r.ok) throw await toError(r)
  return r
}

export const get = <T,>(path: string, signal?: AbortSignal) => request(path, { signal }).then((r) => r.json() as Promise<T>)
export const send = <T,>(method: 'POST' | 'PATCH', path: string, body: unknown = {}) =>
  request(path, { method, body: JSON.stringify(body) }).then((r) => r.json() as Promise<T>)

/** Genera tráfico de prueba; avisa si el servidor dejó de aceptarlo por el límite. */
export async function sendTraffic(body: { scenario: string; count?: number; source_id?: string }) {
  const { responses } = await send<{ responses: Record<string, number> }>('POST', '/api/demo/traffic', body)
  if (responses['429']) throw new ApiError(429, 'workspace_event_limit')
}

const MESSAGES: Record<string, string> = {
  not_replayable: 'Este evento ya no se puede reinyectar: su estado cambió.',
  not_in_dlq: 'Este evento ya salió de la DLQ.',
  invalid_json: 'El payload no es JSON válido.',
  workspace_event_limit: 'Llegaste al límite de eventos de la demo. Reinicia para seguir.',
  workspace_action_limit: 'Llegaste al límite de acciones de la demo. Reinicia para seguir.',
  attempt_limit: 'Este evento ya alcanzó el máximo de intentos.',
  invalid_input: 'Hay un dato que el servidor no acepta.',
  too_many_workspaces: 'Se abrieron demasiadas demos desde tu red. Intenta en una hora.',
  demo_full: 'La demo está llena en este momento. Intenta más tarde.',
  body_too_large: 'El payload supera los 32 KB.',
}
export const explain = (e: unknown) =>
  e instanceof ApiError ? MESSAGES[e.code] ?? `El servidor respondió con un error (${e.code}).` : 'No hay conexión con el servidor.'

/** Contador que sube cuando el servidor avisa de un cambio; con respaldo cada 15 s. */
export function useLive() {
  const [tick, setTick] = useState(0)
  const [online, setOnline] = useState(false)
  const bump = useCallback(() => setTick((t) => t + 1), [])
  useEffect(() => {
    const abort = new AbortController()
    const poll = setInterval(bump, 15_000)
    ;(async () => {
      while (!abort.signal.aborted) {
        try {
          // fetch en vez de EventSource: permite mandar el token en una cabecera y no en la URL.
          const reader = (await request('/api/stream', { signal: abort.signal })).body!.getReader()
          const text = new TextDecoder()
          setOnline(true)
          bump()
          for (let chunk = await reader.read(); !chunk.done; chunk = await reader.read())
            if (text.decode(chunk.value).includes('event: change')) bump()
        } catch { /* reconecta abajo */ }
        if (abort.signal.aborted) return
        setOnline(false)
        await new Promise((r) => setTimeout(r, 2000))
      }
    })()
    return () => { abort.abort(); clearInterval(poll) }
  }, [bump])
  return { tick, online, bump }
}

export function useData<T>(path: string | null, tick: number) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null })
  const seq = useRef(0)
  useEffect(() => {
    if (!path) return
    const mine = ++seq.current
    get<T>(path).then(
      (data) => { if (mine === seq.current) setState({ path, data }) },
      (e) => { if (mine === seq.current) setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: explain(e) })) },
    )
  }, [path, tick])
  return state.path === path ? state : { data: undefined, error: undefined }
}
