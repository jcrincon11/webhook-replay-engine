import { useState } from 'react'
import { BASE, send, sendTraffic, type Behavior, type Source } from '../api'
import { BEHAVIOR } from '../labels'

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
    <section className="panel p-4">
      <h2 className="font-semibold">Pruébalo en tres pasos</h2>
      <p className="mt-1 text-sm text-soft">Un sistema se cae, los pagos no se pierden y los recuperas con un clic.</p>
      <ol className="mt-3 space-y-2">
        {steps.map((s, i) => (
          <li key={s.text}>
            <button className={`btn w-full justify-start ${s.on ? 'btn-main' : ''}`} disabled={!s.on} onClick={s.go}>
              <span className="tabular-nums">{i + 1}.</span>{s.text}
            </button>
          </li>
        ))}
      </ol>
      {down && ep.waiting > 0 && <p className="mt-2 text-sm text-wait">Reintentando {ep.waiting}…</p>}
    </section>
  )
}

export function Traffic({ run }: { run: Run }) {
  return (
    <section className="panel p-4">
      <h2 className="font-semibold">Enviar tráfico</h2>
      <div className="mt-3 flex flex-wrap gap-2">
        {SCENARIOS.map(([scenario, label, count]) => (
          <button key={scenario} className="btn" onClick={() => run(() => sendTraffic({ scenario, count }), `Enviado: ${label.toLowerCase()}.`)}>{label}</button>
        ))}
      </div>
    </section>
  )
}

export function Destinations({ sources, run }: { sources: Source[]; run: Run }) {
  return (
    <section className="panel p-4">
      <h2 className="font-semibold">Destinos</h2>
      <ul className="mt-1 divide-y divide-line">
        {sources.map(({ name, endpoint: ep }) => {
          const patch = (body: object, done: string) => run(() => send('PATCH', `/api/endpoints/${ep.id}`, body), done)
          return (
            <li key={ep.id} className="py-3 last:pb-0">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="font-medium">{ep.name}</h3>
                  <p className="text-sm text-soft">Recibe de {name}</p>
                </div>
                <button className="btn" aria-label={`${ep.paused ? 'Reanudar' : 'Pausar'} ${ep.name}`}
                  onClick={() => patch({ paused: !ep.paused }, ep.paused ? `${ep.name} reanudado.` : `${ep.name} en pausa: sus eventos esperan en la cola.`)}>
                  {ep.paused ? 'Reanudar' : 'Pausar'}
                </button>
              </div>
              <div className="mt-2 flex gap-2">
                <select className="field min-w-0 flex-1" aria-label={`Comportamiento de ${ep.name}`} value={ep.behavior}
                  onChange={(e) => patch({ behavior: e.target.value }, `${ep.name}: ${BEHAVIOR[e.target.value as Behavior].toLowerCase()}.`)}>
                  {Object.entries(BEHAVIOR).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
                <select className="field" aria-label={`Límite de envíos a ${ep.name}`} value={ep.rate_per_second}
                  onChange={(e) => patch({ rate_per_second: Number(e.target.value) }, `${ep.name}: hasta ${e.target.value} por segundo.`)}>
                  {[...new Set([1, 5, 10, 50, ep.rate_per_second])].sort((a, b) => a - b).map((r) => <option key={r} value={r}>{r}/s</option>)}
                </select>
              </div>
              {(ep.paused || ep.waiting > 0) && (
                <p className="mt-2 text-sm text-wait">{ep.paused ? 'En pausa. ' : ''}{ep.waiting} en espera</p>
              )}
            </li>
          )
        })}
      </ul>
    </section>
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
      <summary className="cursor-pointer font-semibold">Envía el tuyo desde la terminal</summary>
      <p className="mt-2 text-sm text-soft">Firma un webhook con el secreto de {source.name} (Bash).</p>
      <pre className="mt-2 max-h-64 overflow-auto rounded-md bg-ground p-3 font-mono text-xs" tabIndex={0}>{code}</pre>
      <button className="btn mt-2" onClick={() => navigator.clipboard.writeText(code).then(() => setCopied(true), () => setCopied(false))}>
        {copied ? 'Copiado' : 'Copiar'}
      </button>
    </details>
  )
}
