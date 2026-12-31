import { useData, type AuditEntry, type Job, type Rejection } from '../api'
import { BEHAVIOR, REJECTION, time } from '../labels'

const Empty = ({ children }: { children: string }) => <p className="px-3 py-12 text-center text-muted">{children}</p>

function describe(a: AuditEntry): string {
  const d = a.detail as Record<string, any>
  const dry = d.dry_run ? 'Simulación: ' : ''
  switch (a.action) {
    case 'replay': return `${dry}Replay ${d.edited ? 'con payload editado' : 'individual'}`
    case 'replay_batch': return `${dry}Replay por lote, ${d.total} ${d.total === 1 ? 'evento' : 'eventos'}`
    case 'discard': return 'Evento descartado'
    case 'reset': return 'Demo reiniciada'
    case 'endpoint_update': return `${d.endpoint}: ${[
      d.paused != null && (d.paused ? 'en pausa' : 'reanudado'), d.behavior && BEHAVIOR[d.behavior as keyof typeof BEHAVIOR].toLowerCase(),
      d.rate_per_second && `hasta ${d.rate_per_second} por segundo`, d.url && 'nueva dirección'].filter(Boolean).join(', ')}`
    default: return a.action
  }
}

export function Audit({ tick }: { tick: number }) {
  const { data } = useData<AuditEntry[]>('/api/audit', tick)
  if (!data?.length) return <Empty>{data ? 'Aquí queda cada replay, descarte y pausa, con su motivo.' : 'Cargando…'}</Empty>
  return <ul className="divide-y divide-rule text-sm">{data.map((a) => (
    <li key={a.id} className="flex flex-wrap gap-x-3 px-4 py-2.5">
      <span className="font-mono tabular-nums text-cool">{time(a.created_at)}</span><span className="font-medium">{describe(a)}</span>
      {a.external_event_id && <span className="font-mono text-[13px] text-muted">{a.external_event_id}</span>}
      {typeof a.detail.reason === 'string' && <span className="text-person">Motivo: {a.detail.reason}</span>}
    </li>))}</ul>
}

export function Jobs({ tick }: { tick: number }) {
  const all = useData<Job[]>('/api/replay-jobs', tick).data
  const data = all?.filter((j) => !j.dry_run)
  if (!data?.length) return <Empty>{data ? 'Aún no has reinyectado eventos.' : 'Cargando…'}</Empty>
  return <ul className="divide-y divide-rule text-sm">{data.map((j) => {
    const pending = j.total_matched - j.succeeded - j.failed
    return <li key={j.id} className="flex flex-wrap gap-x-4 px-4 py-2.5 tabular-nums">
      <span className="font-mono text-cool">{time(j.created_at)}</span>
      <span className="font-medium">{j.filter_query.event_id ? 'Individual' : 'Por lote'}, {j.total_matched}</span>
      <span className="text-ok">{j.succeeded} {j.succeeded === 1 ? 'entregado' : 'entregados'}</span>
      {j.failed > 0 && <span className="text-bad">{j.failed} de vuelta en DLQ</span>}
      {pending > 0 && <span className="text-cool">{pending} pendientes</span>}
    </li>
  })}</ul>
}

export function Rejections({ tick }: { tick: number }) {
  const { data } = useData<Rejection[]>('/api/rejections', tick)
  if (!data?.length) return <Empty>{data ? 'Nada rechazado. Prueba a enviar una firma falsa.' : 'Cargando…'}</Empty>
  return <ul className="divide-y divide-rule text-sm">{data.map((r) => (
    <li key={r.id} className="flex flex-wrap gap-x-3 px-4 py-2.5"><span className="font-mono tabular-nums text-cool">{time(r.created_at)}</span>
      <span className="font-medium text-bad">{REJECTION[r.reason] ?? r.reason}</span><span className="text-muted">{r.source}</span></li>))}</ul>
}
