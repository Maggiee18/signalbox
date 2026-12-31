import { type ReactNode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ApiError, api, type Call, type Session } from './api'
import './style.css'
import { Calls, Keys, link, Overview, Signal, SignIn, UsageView } from './views'

/** Loads data for a page, again when the reader comes back to it. Nothing polls, so an idle session can expire. */
function useLoad<T>(load: () => Promise<T>, onSignedOut: () => void) {
  const [state, set] = useState<{ data?: T; error?: string }>({})
  const reload = useCallback(() => {
    let current = true
    load().then((data) => current && set({ data }), (e: ApiError) => {
      if (!current) return
      if (e.status === 401) onSignedOut()
      else set((old) => ({ ...old, error: e.message }))
    })
    return () => { current = false }
  }, [load, onSignedOut])
  useEffect(() => {
    const stop = reload()
    window.addEventListener('focus', reload)
    return () => { stop(); window.removeEventListener('focus', reload) }
  }, [reload])
  return { ...state, reload }
}

function Loaded<T>({ load, onSignedOut, children }: {
  load: () => Promise<T>; onSignedOut: () => void; children: (data: T, reload: () => void) => ReactNode
}) {
  const { data, error, reload } = useLoad(load, onSignedOut)
  return (
    <>
      {error && <p className="trouble" role="alert">{error} <button className="plain" onClick={reload}>Try again</button></p>}
      {data === undefined ? !error && <p>Loading</p> : children(data, reload)}
    </>
  )
}

type PageProps = { name: string; onSignedOut: () => void }

function UsagePage({ name, days, onSignedOut }: PageProps & { days: string }) {
  const load = useCallback(() => api.usage(name, days), [name, days])
  return <Loaded load={load} onSignedOut={onSignedOut}>{(usage) => <UsageView name={name} days={days} usage={usage} />}</Loaded>
}

function CallsPage({ name, onSignedOut }: PageProps) {
  const [failed, setFailed] = useState(false)
  const [older, setOlder] = useState<{ calls: Call[]; next: string | null } | null>(null)
  const [error, setError] = useState('')
  const load = useCallback(() => { setOlder(null); return api.calls(name, failed) }, [name, failed])
  return (
    <>
      <label className="check"><input type="checkbox" checked={failed} onChange={(e) => setFailed(e.target.checked)} /> Only failed calls</label>
      <Loaded load={load} onSignedOut={onSignedOut}>{(first) => {
        const next = older ? older.next : first.next
        const more = () => api.calls(name, failed, next ?? '').then(
          (page) => { setError(''); setOlder({ calls: [...(older?.calls ?? []), ...page.calls], next: page.next }) },
          (e: ApiError) => (e.status === 401 ? onSignedOut() : setError(e.message)))
        return (
          <>
            <Calls calls={[...first.calls, ...(older?.calls ?? [])]} />
            {error && <p className="trouble" role="alert">{error}</p>}
            {next && <button onClick={more}>Show older calls</button>}
          </>
        )
      }}</Loaded>
    </>
  )
}

function KeysPage({ name, onSignedOut }: PageProps) {
  const [newKey, setNewKey] = useState('')
  const [error, setError] = useState('')
  const load = useCallback(() => api.keys(name), [name])
  const change = (work: Promise<unknown>, done: () => void) =>
    work.then(() => { setError(''); done() }, (e: ApiError) => (e.status === 401 ? onSignedOut() : setError(e.message)))
  return (
    <Loaded load={load} onSignedOut={onSignedOut}>{(keys, reload) => (
      <>
        {error && <p className="trouble" role="alert">{error}</p>}
        <Keys keys={keys} newKey={newKey}
          onCreate={() => change(api.createKey(name).then((made) => setNewKey(made.key)), reload)}
          onRevoke={(id) => change(api.revokeKey(name, id), reload)} />
      </>
    )}</Loaded>
  )
}

/** The address after # says which page to show: nothing, #/app, #/app/30, #/app/calls or #/app/keys. */
function readAddress() {
  try {
    const [name = '', page = '7'] = window.location.hash.replace(/^#\/?/, '').split('/').map(decodeURIComponent)
    return { name, page }
  } catch {
    return { name: '', page: '7' }
  }
}

function Page({ onSignedOut }: { onSignedOut: () => void }) {
  const [{ name, page }, go] = useState(readAddress)
  useEffect(() => {
    const moved = () => go(readAddress())
    window.addEventListener('hashchange', moved)
    return () => window.removeEventListener('hashchange', moved)
  }, [])
  if (!name) return <Loaded load={api.apps} onSignedOut={onSignedOut}>{(apps) => <Overview apps={apps} />}</Loaded>
  const tabs = [['', 'Usage'], ['calls', 'Calls'], ['keys', 'Keys']] as const
  const tab = page === 'calls' || page === 'keys' ? page : ''
  const shared = { name, onSignedOut }
  return (
    <>
      <h1>{name}</h1>
      <nav className="tabs" aria-label={name}>
        {tabs.map(([id, label]) => <a key={id} href={link(name, id)} aria-current={id === tab ? 'page' : undefined}>{label}</a>)}
      </nav>
      {tab === 'calls' ? <CallsPage key={name} {...shared} /> : tab === 'keys' ? <KeysPage key={name} {...shared} />
        : <UsagePage key={name + page} days={['30', '90'].includes(page) ? page : '7'} {...shared} />}
    </>
  )
}

function Dashboard() {
  const [session, setSession] = useState<Session | null | undefined>(undefined)
  const [error, setError] = useState('')
  const signedOut = useCallback(() => setSession(null), [])
  useEffect(() => {
    api.session().then(setSession, (e: ApiError) => {
      setSession(null)
      if (e.status !== 401) setError(e.message)
    })
  }, [])
  if (session === undefined) return null
  if (!session) {
    return <SignIn error={error} onSubmit={(email, password, code) => {
      api.signIn(email, password, code).then((s) => { setError(''); setSession(s) }, (e: ApiError) => setError(e.message))
    }} />
  }
  return (
    <>
      <header>
        <a className="home" href="#/"><Signal size={36} /> Signalbox</a>
        <span>{session.email}</span>
        <button className="plain" onClick={() => api.signOut().then(signedOut, (e: ApiError) => e.status === 401 ? signedOut() : setError(e.message))}>Sign out</button>
      </header>
      <main>
        {error && <p className="trouble" role="alert">{error}</p>}
        <Page onSignedOut={signedOut} />
      </main>
    </>
  )
}

createRoot(document.getElementById('root')!).render(<Dashboard />)
