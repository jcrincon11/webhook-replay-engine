import { useCallback, useEffect, useRef, useState } from 'react'
import { explain, send, useData, useLive, type Metrics, type Source } from './api'
import { Detail } from './components/Detail'
import { Events } from './components/Events'
import { Flow, type Filter } from './components/Flow'
import { Audit, Jobs, Rejections } from './components/History'
import { Destinations, Guide, SendYourOwn, Traffic } from './components/Lab'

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
      {notice && <p className={`rounded-md px-4 py-2.5 text-sm text-white shadow-lg ${notice.bad ? 'bg-dead' : 'bg-ink'}`}>{notice.text}</p>}
    </div>
  )

  return (
    <div className="mx-auto max-w-7xl px-4 pb-20 pt-5 sm:px-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Webhook Replay Engine</h1>
          <p className="mt-0.5 max-w-prose text-soft">Recibe webhooks, reintenta los que fallan y te deja recuperar los que no llegaron.</p>
        </div>
        <div className="flex items-center gap-3">
          <span className="flex items-center gap-1.5 text-sm text-soft" role="status">
            <span className={`h-2 w-2 rounded-full ${online ? 'bg-ok' : 'bg-wait'}`} aria-hidden="true" />{online ? 'En vivo' : 'Conectando…'}
          </span>
          <button className="btn" onClick={() => run(async () => { await send('POST', '/api/reset'); setFilter(''); setTab('events') }, 'Demo reiniciada.')}>Reiniciar demo</button>
        </div>
      </header>

      {error && !sources && <p className="mt-6 rounded-md border border-dead bg-panel p-4 text-dead" role="alert">{error}</p>}

      <div className="mt-6"><Flow m={metrics} filter={filter} onFilter={show} /></div>

      <div className="mt-6 grid items-start gap-5 lg:grid-cols-[20rem_minmax(0,1fr)]">
        <aside className="space-y-4">
          {sources && <>
            <Guide source={sources[0]} run={run} onDlq={() => show('')} />
            <Traffic run={run} />
            <Destinations sources={sources} run={run} />
            <SendYourOwn source={sources[0]} />
          </>}
        </aside>
        <main ref={views} className="panel min-w-0 overflow-hidden">
          <nav className="flex overflow-x-auto border-b border-line px-1" aria-label="Vistas">
            {(Object.keys(TABS) as Tab[]).map((t) => (
              <button key={t} aria-current={tab === t ? 'page' : undefined} onClick={() => setTab(t)}
                className={`min-h-11 whitespace-nowrap border-b-2 px-3 text-sm font-medium outline-offset-[-2px] ${tab === t ? 'border-post text-ink' : 'border-transparent text-soft hover:text-ink'}`}>{TABS[t]}</button>
            ))}
          </nav>
          {tab === 'events' && <Events tick={tick} filter={filter} onFilter={setFilter} sources={sources ?? []} onOpen={setOpen} run={run} />}
          {tab === 'jobs' && <Jobs tick={tick} />}
          {tab === 'rejections' && <Rejections tick={tick} />}
          {tab === 'audit' && <Audit tick={tick} />}
        </main>
      </div>

      {open ? <Detail id={open} tick={tick} onClose={() => setOpen(null)} run={run} notice={toast} /> : toast}
    </div>
  )
}
