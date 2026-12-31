import type { Metrics, Status } from '../api'
import { ms } from '../labels'

export type Filter = Status | ''

function Reading({ label, value, tone, active, onClick }: {
  label: string; value?: number; tone: string; active: boolean; onClick: () => void
}) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active} className={`row !px-4 !py-3 ${active ? 'bg-deep' : 'bg-panel'}`}>
      <span className={`block font-mono text-[2.074rem] leading-none tabular-nums ${tone}`}>{value ?? '–'}</span>
      <span className={`mt-1.5 block font-medium ${active ? 'text-ink' : 'text-muted'}`}>{label}</span>
    </button>
  )
}

export function Readings({ m, filter, onFilter }: { m?: Metrics; filter: Filter; onFilter: (f: Filter) => void }) {
  const reading = (label: string, value: number | undefined, tone: string, f: Filter) => (
    <Reading label={label} value={value} tone={tone} active={filter === f} onClick={() => onFilter(f)} />
  )
  const facts: [string, string][] = [
    ['Tasa de entrega', m?.delivery_rate == null ? 'sin datos' : `${Math.round(m.delivery_rate * 100)} %`],
    ['Latencia p95', m?.p95_ms == null ? 'sin datos' : ms(m.p95_ms)],
    ['Intentos', String(m?.attempts ?? 0)],
    ['Duplicados frenados', String(m?.duplicates ?? 0)],
    ['Rechazados en la entrada', String(m?.rejected ?? 0)],
  ]
  return (
    <div className="grid grid-cols-2 gap-px bg-rule sm:grid-cols-4 lg:grid-cols-[repeat(4,minmax(0,1fr))_minmax(0,1.5fr)]">
      {reading('Recibidos', m?.received, 'text-ink', '')}
      {reading('En cola', m?.queued, m?.queued ? 'text-cool' : 'text-ink', 'queued')}
      {reading('Entregados', m?.delivered, 'text-ink', 'delivered')}
      {reading('En DLQ, sin entregar', m?.dlq, m?.dlq ? 'text-bad' : 'text-ink', 'dlq')}
      <dl className="col-span-2 grid content-center gap-x-6 gap-y-0.5 bg-panel px-4 py-3 text-sm sm:col-span-4 sm:grid-cols-2 lg:col-span-1 lg:grid-cols-1">
        {facts.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-3"><dt className="text-muted">{k}</dt><dd className="font-mono tabular-nums">{v}</dd></div>
        ))}
      </dl>
    </div>
  )
}
