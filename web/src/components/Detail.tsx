import { useEffect, useRef, useState } from 'react'
import { send, useData, type DryRun, type EventDetail } from '../api'
import { diffLines, pretty } from '../diff'
import { errorText, ms, time } from '../labels'
import { DryRunResult, StatusTag } from './Events'

type Run = (action: () => Promise<unknown>, done?: string) => Promise<void>

export function Detail({ id, tick, onClose, run, notice }: {
  id: string; tick: number; onClose: () => void; run: Run; notice: React.ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const { data: e, error } = useData<EventDetail>(`/api/events/${id}`, tick)
  useEffect(() => { ref.current?.showModal() }, [])
  return (
    <dialog ref={ref} onClose={onClose} onClick={(ev) => ev.target === ref.current && ref.current.close()} aria-labelledby="detalle"
      className="drawer m-0 ml-auto h-dvh max-h-none w-full max-w-2xl border-l border-rule-2 bg-panel p-0 text-ink">
      <div className="min-h-full p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 id="detalle" className="!max-w-none break-all font-mono text-lg !leading-snug !tracking-normal">{e?.external_event_id ?? 'Cargando…'}</h2>
            {e && <p className="mt-1 flex flex-wrap items-center gap-x-3 text-sm text-muted"><StatusTag e={e} />{e.source} → {e.endpoint}, {time(e.created_at)}</p>}
          </div>
          <button type="button" className="btn" onClick={() => ref.current?.close()}>Cerrar</button>
        </div>
        {error && <p className="mt-4 text-bad" role="alert">{error}</p>}
        {e && <Body key={e.id + e.revision_no} e={e} run={run} />}
        {notice}
      </div>
    </dialog>
  )
}

function Body({ e, run }: { e: EventDetail; run: Run }) {
  const original = pretty(e.body)
  const current = pretty(e.revisions.at(-1)?.body ?? e.body)
  const [draft, setDraft] = useState(current)
  const [reason, setReason] = useState('')
  const [dry, setDry] = useState<DryRun | null>(null)
  const replayable = e.status === 'dlq' || e.status === 'delivered'
  const edited = draft !== current
  const missing = edited && !reason.trim()
  const body = edited ? { payload: draft, reason } : reason.trim() ? { reason } : {}
  const diff = draft !== original ? diffLines(original, draft) : null

  return (
    <div className="mt-6 space-y-7">
      {e.duplicate_of && <p className="text-sm">Copia de un evento que ya se había recibido. No se entregó otra vez.
        {e.payload_mismatch && <strong className="text-bad"> Trae el mismo id con otro contenido: conviene revisar el origen.</strong>}</p>}

      <section>
        <h3>Payload</h3>
        <textarea className="mt-2 w-full rounded-ctl border border-rule-2 bg-deep p-3 font-mono text-[13px] read-only:border-rule read-only:text-ink-2"
          rows={Math.min(16, draft.split('\n').length + 1)} spellCheck={false} aria-label="Payload" readOnly={!replayable} value={draft}
          onChange={(ev) => { setDraft(ev.target.value); setDry(null) }} />
        {diff && (
          <div className="mt-2">
            <p className="text-sm text-muted">Cambios frente al original, que se conserva intacto:</p>
            <pre className="mt-1 max-h-64 overflow-auto rounded-ctl border border-rule bg-deep py-2 font-mono text-[13px]" tabIndex={0}>
              {diff.map((l, i) => (
                <div key={i} className={`px-3 ${l.kind === 'add' ? 'bg-ok-soft text-ok' : l.kind === 'del' ? 'bg-bad-soft text-bad' : 'text-muted'}`}>
                  {{ add: '+ ', del: '- ', same: '  ' }[l.kind]}{l.text}
                </div>
              ))}
            </pre>
          </div>
        )}
        {replayable && (
          <div className="mt-3 space-y-2">
            <label className="block text-sm"><span className="text-muted">Motivo {edited ? '(obligatorio al editar)' : '(obligatorio para descartar)'}</span>
              <input className="field mt-1 w-full" name="reason" autoComplete="off" maxLength={300} value={reason} onChange={(ev) => setReason(ev.target.value)} /></label>
            <div className="flex flex-wrap gap-2">
              <button type="button" className="btn btn-main" disabled={missing} onClick={() => run(async () => {
                await send('POST', `/api/events/${e.id}/replay`, body); setDry(null); setReason('')
              }, 'Evento de vuelta en la cola.')}>{edited ? 'Guardar y reinyectar' : 'Reinyectar'}</button>
              <button type="button" className="btn" disabled={missing} onClick={() => run(async () => setDry(await send<DryRun>('POST', `/api/events/${e.id}/replay`, { ...body, dry_run: true })))}>Simular</button>
              {e.status === 'dlq' && <button type="button" className="btn btn-bad" disabled={!reason.trim()} onClick={() => run(
                () => send('POST', `/api/events/${e.id}/discard`, { reason }), 'Evento descartado.')}>Descartar</button>}
            </div>
            {dry && <DryRunResult r={dry} />}
          </div>
        )}
      </section>

      <section>
        <h3>Intentos</h3>
        {e.attempts.length === 0 && <p className="mt-1 text-sm text-muted">Todavía no se ha intentado entregar.</p>}
        <ol className="mt-2 divide-y divide-rule border-y border-rule empty:hidden">
          {e.attempts.map((a) => (
            <li key={a.id} className="py-2">
              <details>
                <summary className="flex cursor-pointer flex-wrap items-baseline gap-x-3 text-sm">
                  <span className="w-5 font-mono tabular-nums text-muted">{a.attempt_no}</span>
                  <span className={`font-medium ${a.outcome === 'delivered' ? 'text-ok' : 'text-bad'}`}>
                    {a.outcome === 'delivered' ? `${a.http_status}, entregado` : errorText(a.error_type)}</span>
                  <span className="font-mono tabular-nums text-cool">{ms(a.latency_ms)}</span>
                  {a.replay_job_id && <span className="text-person">Replay</span>}
                  {a.revision_no > 0 && <span className="text-person">versión {a.revision_no}</span>}
                  <span className="ml-auto font-mono tabular-nums text-muted">{time(a.attempted_at)}</span>
                </summary>
                <Headers h={a.request_headers} />
                {a.response_excerpt && <pre className="mt-2 overflow-auto whitespace-pre-wrap break-all rounded-ctl bg-deep p-3 font-mono text-xs">{a.response_excerpt}</pre>}
              </details>
            </li>
          ))}
        </ol>
      </section>

      {e.revisions.length > 0 && <section>
        <h3>Ediciones</h3>
        <ul className="mt-1 text-sm">{e.revisions.map((r) => <li key={r.revision_no}>Versión {r.revision_no}, {time(r.created_at)}: {r.reason}</li>)}</ul>
      </section>}

      <details><summary className="cursor-pointer font-medium">Cabeceras recibidas</summary><Headers h={e.headers} /></details>
    </div>
  )
}

const Headers = ({ h }: { h: Record<string, string> }) => (
  <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 rounded-ctl bg-deep p-3 font-mono text-xs">
    {Object.entries(h).map(([k, v]) => <div key={k} className="contents"><dt className="text-muted">{k}</dt><dd className="break-all">{v}</dd></div>)}
  </dl>
)
