import { useCallback, useEffect, useRef, useState } from 'react'
import { explain, send, useData, useLive, type Metrics, type Source } from './api'
import { Detail } from './components/Detail'
import { Events } from './components/Events'
import { Readings, type Filter } from './components/Flow'
import { Audit, Jobs, Rejections } from './components/History'
import { Guide, Routes, SendYourOwn, Traffic } from './components/Lab'

const TABS = { events: 'Eventos', jobs: 'Replays', rejections: 'Rechazados', audit: 'Auditoría' }
type Tab = keyof typeof TABS

export function App() {
  const { tick, online, bump } = useLive()
  const { data: sources, error } = useData<Source[]>('/api/sources', tick)
  const { data: metrics } = useData<Metrics>('/api/metrics', tick)
  const [tab, setTab] = useState<Tab>('events')
  const [filter, setFilter] = useState<Filter>('')
  const [open, setOpen] = useState<string | null>(null)
  const [notice, setNotice] = useState<{ text: string; bad: boolean } | null>(null)

  const run = useCallback(async (action: () => Promise<unknown>, done?: string) => {
    try {
      await action()
      setNotice(done ? { text: done, bad: false } : null)
    } catch (e) {
      setNotice({ text: explain(e), bad: true })
    }
    bump()
  }, [bump])
  useEffect(() => {
    if (!notice) return
    const t = setTimeout(() => setNotice(null), 6000)
    return () => clearTimeout(t)
  }, [notice])

  const views = useRef<HTMLElement>(null)
  const show = (f: Filter) => {
    setTab('events')
    setFilter(f)
    // En móvil la lista queda debajo de los controles.
    if (views.current && views.current.getBoundingClientRect().top > innerHeight) views.current.scrollIntoView()
  }
  const toast = (
    <div aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-4 z-10 flex justify-center">
      {notice && <p key={notice.text} className={`toast rounded-ctl border px-4 py-2.5 text-sm ${notice.bad ? 'border-bad bg-bad-soft text-bad' : 'border-rule-2 bg-deep text-ink'}`}>{notice.text}</p>}
    </div>
  )

  return (
    <div className="mx-auto max-w-[80rem] px-4 pb-20 sm:px-6">
      <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 py-5 sm:flex-nowrap">
        <div className="min-w-0">
          <h1 className="!max-w-none !text-[1.44rem]">Webhook Replay Engine</h1>
          <p className="mt-1.5 text-sm text-muted">Recibe webhooks, reintenta los que fallan y te deja recuperar los que no llegaron.</p>
        </div>
        <div className="flex shrink-0 items-center gap-4">
          <span className={`text-sm font-medium ${online ? 'text-cool' : 'text-muted'}`} role="status">{online ? 'En vivo' : 'Conectando…'}</span>
          <button type="button" className="btn" onClick={() => run(async () => { await send('POST', '/api/reset'); setFilter(''); setTab('events') }, 'Demo reiniciada.')}>Reiniciar demo</button>
        </div>
      </header>

      {error && !sources && <p className="mb-5 rounded-card border border-bad bg-bad-soft p-4 text-bad" role="alert">{error}</p>}

      <section className="panel" aria-label="Recorrido de los eventos">
        {sources ? <>
          <div className="border-b border-rule p-4"><Guide source={sources[0]} run={run} onDlq={() => show('')} /></div>
          <Routes sources={sources} run={run} />
        </> : !error && <p className="px-4 py-24 text-center text-muted">Cargando…</p>}
        <div className="border-t border-rule"><Readings m={metrics} filter={filter} onFilter={show} /></div>
      </section>

      <div className="mt-5 grid items-start gap-5 lg:grid-cols-[14rem_minmax(0,1fr)]">
        <aside className="min-w-0"><Traffic run={run} /></aside>
        <main ref={views} className="panel min-w-0">
          <nav className="flex overflow-x-auto border-b border-rule" aria-label="Vistas">
            {(Object.keys(TABS) as Tab[]).map((t) => (
              <button type="button" key={t} aria-current={tab === t ? 'page' : undefined} onClick={() => setTab(t)}
                className={`row !w-auto whitespace-nowrap !py-3 font-medium ${tab === t ? 'bg-cool-soft text-cool' : 'text-muted'}`}>{TABS[t]}</button>
            ))}
          </nav>
          {tab === 'events' && <Events tick={tick} filter={filter} onFilter={setFilter} sources={sources ?? []} onOpen={setOpen} run={run} />}
          {tab === 'jobs' && <Jobs tick={tick} />}
          {tab === 'rejections' && <Rejections tick={tick} />}
          {tab === 'audit' && <Audit tick={tick} />}
        </main>
      </div>
      {sources && <div className="mt-5"><SendYourOwn source={sources[0]} /></div>}

      {open ? <Detail id={open} tick={tick} onClose={() => setOpen(null)} run={run} notice={toast} /> : toast}
    </div>
  )
}
