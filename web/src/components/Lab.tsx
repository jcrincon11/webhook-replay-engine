import { useState } from 'react'
import { BASE, send, sendTraffic, type Behavior, type Source } from '../api'
import { BEHAVIOR, WIRE } from '../labels'

type Run = (action: () => Promise<unknown>, done?: string) => Promise<void>

const SCENARIOS = [
  ['mixed', 'Tráfico variado', 1], ['healthy', '10 eventos sanos', 10], ['duplicate', 'Un duplicado', 1],
  ['flaky', '503 intermitente', 3], ['slow_once', 'Un timeout', 1], ['schema_error', 'Esquema inválido', 1],
  ['invalid_signature', 'Firma falsa', 1], ['expired', 'Mensaje viejo', 1],
] as const

/** Recorrido guiado: caída, acumulación en DLQ y recuperación. */
export function Guide({ source, run, onDlq }: { source: Source; run: Run; onDlq: () => void }) {
  const ep = source.endpoint
  const down = ep.behavior === 'down'
  const setBehavior = (behavior: Behavior) => send('PATCH', `/api/endpoints/${ep.id}`, { behavior })
  const steps = [
    { text: `Tumba ${ep.name}`, on: !down, go: () => run(() => setBehavior('down'), `${ep.name} ahora responde 503.`) },
    { text: 'Envía 5 pagos', on: down && ep.waiting + ep.recoverable === 0, go: () => run(
      () => sendTraffic({ scenario: 'healthy', source_id: source.id, count: 5 }),
      'Se reintentan 5 veces con esperas crecientes. En unos 15 segundos caen a la DLQ.') },
    { text: 'Repara y reinyecta', on: down && ep.recoverable > 0 && ep.waiting === 0, go: () => run(async () => {
      await setBehavior('healthy')
      await send('POST', '/api/replay-jobs', { source_id: source.id, error_class: 'transient' })
      onDlq()
    }, `${ep.name} volvió. Los eventos retenidos se están entregando.`) },
  ]
  return (
    <section className="gap-x-5 lg:flex lg:items-center" aria-labelledby="guia">
      <div className="min-w-0 flex-1">
        <h2 id="guia">Pruébalo en tres pasos</h2>
        <p className="mt-1 text-sm text-muted">
          {down && ep.waiting > 0 ? `Reintentando ${ep.waiting}…` : 'Un sistema se cae, los pagos no se pierden y los recuperas con un clic.'}
        </p>
      </div>
      <ol className="mt-3 grid gap-2 sm:grid-cols-3 lg:mt-0">
        {steps.map((s, i) => (
          <li key={s.text}>
            <button type="button" className={`btn w-full ${s.on ? 'btn-main' : ''}`} disabled={!s.on} onClick={s.go}>
              <span className="tabular-nums">{i + 1}.</span>{s.text}
            </button>
          </li>
        ))}
      </ol>
    </section>
  )
}

export function Traffic({ run }: { run: Run }) {
  return (
    <section className="panel">
      <h2 className="!max-w-none border-b border-rule px-4 py-3">Enviar tráfico</h2>
      <ul className="grid grid-cols-2 gap-px bg-rule sm:grid-cols-4 lg:grid-cols-1">
        {SCENARIOS.map(([scenario, label, count]) => (
          <li key={scenario} className="bg-panel">
            <button type="button" className="row font-medium" onClick={() => run(() => sendTraffic({ scenario, count }), `Enviado: ${label.toLowerCase()}.`)}>{label}</button>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** El tendido: una línea por destino, con su estado y sus controles encima. */
export function Routes({ sources, run }: { sources: Source[]; run: Run }) {
  return (
    <ul className="divide-y divide-rule" aria-label="Destinos">
      {sources.map(({ id, name, event_type, endpoint: ep }) => {
        const patch = (body: object, done: string) => run(() => send('PATCH', `/api/endpoints/${ep.id}`, body), done)
        const note = ep.paused ? 'en pausa' : WIRE[ep.behavior]
        const waiting = ep.waiting > 0 ? `${ep.waiting} en espera` : ''
        return (
          <li key={id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-3 px-4 py-3 sm:grid-cols-[10rem_minmax(5rem,1fr)_7rem] lg:grid-cols-[10rem_minmax(5rem,1fr)_7.5rem_auto]">
            <div className="min-w-0">
              <p className="font-medium leading-tight">{name}</p>
              <p className="truncate font-mono text-[13px] text-muted">{event_type}</p>
            </div>
            <div className="wire order-3 col-span-2 sm:order-none sm:col-span-1" data-state={ep.paused ? 'held' : note ? 'cut' : 'open'} data-busy={ep.waiting > 0 && !ep.paused}>
              <i />
              {(note || waiting) && <><span className="whitespace-nowrap font-mono text-[13px]">{[note, waiting].filter(Boolean).join(', ')}</span><i /></>}
            </div>
            <h3 className="text-right lg:text-left">{ep.name}</h3>
            <div className="order-4 col-span-2 flex gap-2 sm:order-none sm:col-span-3 lg:col-span-1">
              <select className="field min-w-0 flex-1 lg:w-48 lg:flex-none" aria-label={`Comportamiento de ${ep.name}`} value={ep.behavior}
                onChange={(e) => patch({ behavior: e.target.value }, `${ep.name}: ${BEHAVIOR[e.target.value as Behavior].toLowerCase()}.`)}>
                {Object.entries(BEHAVIOR).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </select>
              <select className="field" aria-label={`Límite de envíos a ${ep.name}`} value={ep.rate_per_second}
                onChange={(e) => patch({ rate_per_second: Number(e.target.value) }, `${ep.name}: hasta ${e.target.value} por segundo.`)}>
                {[...new Set([1, 5, 10, 50, ep.rate_per_second])].sort((a, b) => a - b).map((r) => <option key={r} value={r}>{r}/s</option>)}
              </select>
              <button type="button" className="btn w-24" aria-label={`${ep.paused ? 'Reanudar' : 'Pausar'} ${ep.name}`}
                onClick={() => patch({ paused: !ep.paused }, ep.paused ? `${ep.name} reanudado.` : `${ep.name} en pausa: sus eventos esperan en la cola.`)}>
                {ep.paused ? 'Reanudar' : 'Pausar'}
              </button>
            </div>
          </li>
        )
      })}
    </ul>
  )
}

export function SendYourOwn({ source }: { source: Source }) {
  const [copied, setCopied] = useState(false)
  const code = `URL='${BASE || location.origin}/ingest/${source.id}'
SECRET='${source.secret}'
ID="evt_$(date +%s)"; TS=$(date +%s)
BODY='{"type":"${source.event_type}","amount":150000}'
KEY=$(printf %s "\${SECRET#whsec_}" | base64 -d | od -An -tx1 | tr -d ' \\n')
SIG=$(printf %s "$ID.$TS.$BODY" | openssl dgst -sha256 -mac HMAC -macopt hexkey:$KEY -binary | base64)
curl -i "$URL" -H "webhook-id: $ID" -H "webhook-timestamp: $TS" \\
  -H "webhook-signature: v1,$SIG" -H 'content-type: application/json' -d "$BODY"`
  return (
    <details className="panel p-4">
      <summary className="cursor-pointer font-medium">Envía el tuyo desde la terminal</summary>
      <p className="mt-2 text-sm text-muted">Firma un webhook con el secreto de {source.name} (Bash).</p>
      <pre className="mt-2 max-h-64 overflow-auto rounded-ctl bg-deep p-3 font-mono text-xs" tabIndex={0}>{code}</pre>
      <button type="button" className="btn mt-2" onClick={() => navigator.clipboard.writeText(code).then(() => setCopied(true), () => setCopied(false))}>
        {copied ? 'Copiado' : 'Copiar'}
      </button>
    </details>
  )
}
