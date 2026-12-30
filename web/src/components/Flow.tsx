import type { Metrics, Status } from '../api'
import { ms } from '../labels'

export type Filter = Status | ''

function Stage({ label, value, tone, active, onClick }: {
  label: string; value?: number; tone: string; active: boolean; onClick: () => void
}) {
  return (
    <button onClick={onClick} aria-pressed={active}
      className={`w-full rounded-lg border px-4 py-3 text-left transition-colors ${active ? 'border-ink bg-panel' : 'border-line bg-panel hover:border-soft'}`}>
      <span className={`block text-3xl font-semibold tabular-nums leading-tight ${tone}`}>{value ?? '–'}</span>
      <span className="text-sm text-soft">{label}</span>
    </button>
  )
}

const Arrow = () => (
  <svg viewBox="0 0 24 12" className="hidden h-3 w-6 shrink-0 text-soft sm:block" aria-hidden="true">
    <path d="M0 6h21m-5-4.500L21 6l-5 4.500" fill="none" stroke="currentColor" strokeWidth="1.500" />
  </svg>
)

export function Flow({ m, filter, onFilter }: { m?: Metrics; filter: Filter; onFilter: (f: Filter) => void }) {
  const stage = (label: string, value: number | undefined, tone: string, f: Filter) => (
    <Stage label={label} value={value} tone={tone} active={filter === f} onClick={() => onFilter(f)} />
  )
  return (
    <section aria-label="Recorrido de los eventos">
      <div className="grid grid-cols-2 items-center gap-2 sm:flex">
        {stage('Recibidos', m?.received, 'text-ink', '')}
        <Arrow />
        {stage('En cola', m?.queued, m?.queued ? 'text-wait' : 'text-ink', 'queued')}
        <Arrow />
        {stage('Entregados', m?.delivered, 'text-ok', 'delivered')}
        {stage('En DLQ, sin entregar', m?.dlq, m?.dlq ? 'text-dead' : 'text-ink', 'dlq')}
      </div>
      <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm text-soft [&_dd]:font-medium [&_dd]:tabular-nums [&_dd]:text-ink [&_div]:flex [&_div]:gap-1.5">
        <div><dt>Tasa de entrega</dt><dd>{m?.delivery_rate == null ? 'sin datos' : `${Math.round(m.delivery_rate * 100)} %`}</dd></div>
        <div><dt>Latencia p95</dt><dd>{m?.p95_ms == null ? 'sin datos' : ms(m.p95_ms)}</dd></div>
        <div><dt>Intentos</dt><dd>{m?.attempts ?? 0}</dd></div>
        <div><dt>Duplicados frenados</dt><dd>{m?.duplicates ?? 0}</dd></div>
        <div><dt>Rechazados en la entrada</dt><dd>{m?.rejected ?? 0}</dd></div>
      </dl>
    </section>
  )
}
