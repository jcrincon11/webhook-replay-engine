import type { Behavior, EventRow, Status } from './api'

export const STATUS: Record<Status, { text: string; tone: string; dot: string }> = {
  queued: { text: 'En cola', tone: 'text-wait', dot: 'bg-wait' },
  delivering: { text: 'Entregando', tone: 'text-post', dot: 'bg-post' },
  delivered: { text: 'Entregado', tone: 'text-ok', dot: 'bg-ok' },
  dlq: { text: 'En DLQ', tone: 'text-dead', dot: 'bg-dead' },
  duplicate: { text: 'Duplicado', tone: 'text-soft', dot: 'bg-soft' },
  discarded: { text: 'Descartado', tone: 'text-soft', dot: 'bg-soft' },
}
export const statusText = (e: EventRow) => (e.status === 'queued' && e.cycle_attempts > 0 ? 'Reintentará' : STATUS[e.status].text)

export const BEHAVIOR: Record<Behavior, string> = {
  healthy: 'Funciona', down: 'Caído (503)', slow: 'No responde (timeout)', rate_limited: 'Saturado (429)',
}
const ERRORS: Record<string, string> = {
  timeout: 'Sin respuesta a tiempo', connection_error: 'No se pudo conectar', worker_lost: 'El worker se detuvo varias veces',
  http_422: '422, esquema inválido', http_429: '429, destino saturado', http_503: '503, no disponible',
}
export const errorText = (t: string | null) => (t ? ERRORS[t] ?? t.replace('http_', 'HTTP ') : '')

export const REJECTION: Record<string, string> = {
  invalid_signature: 'La firma no coincide', timestamp_out_of_window: 'Mensaje viejo (posible repetición)',
  missing_headers: 'Faltan cabeceras de firma', invalid_timestamp: 'Fecha mal formada',
  invalid_json: 'El cuerpo no es JSON', invalid_event_id: 'Id con formato no permitido',
}
const TIME = new Intl.DateTimeFormat('es-CO', { hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' })
export const time = (iso: string) => TIME.format(new Date(iso))
export const ms = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1).replace('.', ',')} s` : `${Math.round(n)} ms`)
