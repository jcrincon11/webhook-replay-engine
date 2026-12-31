import { useEffect, useState } from 'react'
import { get, send, useData, type DryRun, type EventRow, type Source } from '../api'
import { errorText, STATUS, statusText, time } from '../labels'
import type { Filter } from './Flow'

type Page = { items: EventRow[]; next: number | null }
type Run = (action: () => Promise<unknown>, done?: string) => Promise<void>

export function StatusTag({ e }: { e: EventRow }) {
  return <span className={`chip ${STATUS[e.status].chip}`}>{statusText(e)}</span>
}

export function Events({ tick, filter, onFilter, sources, onOpen, run }: {
  tick: number; filter: Filter; onFilter: (f: Filter) => void; sources: Source[]; onOpen: (id: string) => void; run: Run
}) {
  const [source, setSource] = useState('')
  const [q, setQ] = useState('')
  const [older, setOlder] = useState<Page | null>(null)
  const params = new URLSearchParams({ ...(filter && { status: filter }), ...(source && { source_id: source }), ...(q.trim() && { q: q.trim() }) })
  const path = `/api/events?${params}`
  const { data, error } = useData<Page>(path, tick)
  useEffect(() => setOlder(null), [path])

  // Al cargar más, la primera página sigue viva y no se repiten filas.
  const last = data?.items.at(-1)?.seq ?? Infinity
  const items = [...(data?.items ?? []), ...(older?.items ?? []).filter((e) => e.seq < last)]
  const next = older ? older.next : data?.next
  const more = () => run(async () => {
    const page = await get<Page>(`${path}&before=${next}`)
    setOlder((o) => ({ items: [...(o?.items ?? []), ...page.items], next: page.next }))
  })

  return (
    <div>
      <div className="grid grid-cols-2 gap-2 p-4 sm:grid-cols-[minmax(0,1fr)_auto_auto]">
        <input className="field col-span-2 min-w-0 sm:col-span-1" name="q" autoComplete="off" type="search" placeholder="Buscar por id" aria-label="Buscar por id" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="field min-w-0" aria-label="Estado" value={filter} onChange={(e) => onFilter(e.target.value as Filter)}>
          <option value="">Estado: todos</option>
          {Object.entries(STATUS).map(([k, s]) => <option key={k} value={k}>{s.text}</option>)}
        </select>
        <select className="field min-w-0" aria-label="Origen" value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="">Origen: todos</option>
          {sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
      </div>
      {filter === 'dlq' && items.length > 0 && <BatchBar key={source} source={source} run={run} />}
      {error && <p className="px-3 pb-3 text-sm text-bad" role="alert">{error}</p>}
      {items.length > 0 ? (
        <table className="w-full text-left text-sm">
          <thead className="border-y border-rule text-muted">
            <tr className="[&_th]:px-4 [&_th]:py-2 [&_th]:font-medium">
              <th>Evento</th><th className="hidden md:table-cell">Origen</th><th>Estado</th>
              <th className="hidden text-right sm:table-cell">Intentos</th><th className="hidden xl:table-cell">Último error</th>
              <th className="hidden text-right sm:table-cell">Recibido</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-rule">
            {items.map((e) => (
              <tr key={e.id} className="cursor-pointer hover:bg-deep [&_td]:px-4 [&_td]:py-2.5" onClick={() => onOpen(e.id)}>
                <td><button type="button" className="break-all text-left font-mono text-[13px] text-cool underline decoration-transparent underline-offset-4 hover:decoration-current">{e.external_event_id}</button>
                  <span className="mt-0.5 block text-[13px] text-muted md:hidden">{e.source}<span className="font-mono sm:hidden"> {time(e.created_at)}</span></span></td>
                <td className="hidden md:table-cell">{e.source}</td>
                <td><StatusTag e={e} /></td>
                <td className="hidden text-right font-mono tabular-nums sm:table-cell">{e.attempt_count}</td>
                <td className="hidden text-muted xl:table-cell">{errorText(e.error_type)}{e.payload_mismatch && 'Mismo id, otro contenido'}</td>
                <td className="hidden text-right font-mono tabular-nums text-muted sm:table-cell">{time(e.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : !data ? !error && <p className="border-t border-rule px-4 py-12 text-center text-muted">Cargando…</p> : (
        <p className="border-t border-rule px-3 py-12 text-center text-muted">
          {filter || q || source ? 'Ningún evento coincide con este filtro.' : 'Aún no hay eventos. Empieza por el paso 1 o envía tráfico variado.'}
        </p>
      )}
      {next && <div className="border-t border-rule p-3 text-center"><button type="button" className="btn" onClick={more}>Ver más</button></div>}
    </div>
  )
}

export function DryRunResult({ r }: { r: DryRun }) {
  return (
    <div className="text-sm" role="status">
      <ul className="space-y-0.5">
        {r.checks.map((c) => (
          <li key={c.endpoint + c.name} className={c.ok ? 'text-ok' : 'text-bad'}>{c.endpoint}: {c.name}, {c.ok ? 'sí' : 'no'}</li>
        ))}
      </ul>
      {r.likely_to_fail > 0 && <p className="mt-1 text-ink-2">
        {r.likely_to_fail === 1 ? '1 evento tiene un error permanente y volverá' : `${r.likely_to_fail} eventos tienen un error permanente y volverán`} a fallar si no corriges el payload.</p>}
    </div>
  )
}

function BatchBar({ source, run }: { source: string; run: Run }) {
  const [errorClass, setErrorClass] = useState('transient')
  const [dry, setDry] = useState<DryRun | null>(null)
  const body = { ...(source && { source_id: source }), ...(errorClass && { error_class: errorClass }) }
  return (
    <div className="border-t border-rule bg-deep p-4">
      <div className="flex flex-wrap items-center gap-2">
        <select className="field" aria-label="Qué reinyectar" value={errorClass} onChange={(e) => { setErrorClass(e.target.value); setDry(null) }}>
          <option value="transient">Fallos temporales</option>
          <option value="permanent">Errores permanentes</option>
          <option value="">Toda la DLQ</option>
        </select>
        <button type="button" className="btn" onClick={() => run(async () => setDry(await send<DryRun>('POST', '/api/replay-jobs', { ...body, dry_run: true })))}>Simular</button>
        <button type="button" className="btn !border-person text-person" onClick={() => run(async () => { await send('POST', '/api/replay-jobs', body); setDry(null) }, 'Lote en la cola.')}>Reinyectar lote</button>
        {dry && <span className="text-sm">{dry.total_matched} {dry.total_matched === 1 ? 'evento coincide' : 'eventos coinciden'}</span>}
      </div>
      {dry && <div className="mt-2"><DryRunResult r={dry} /></div>}
    </div>
  )
}
