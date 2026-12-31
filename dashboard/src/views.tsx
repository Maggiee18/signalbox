// What each page looks like, given its data. React escapes every value shown here, and nothing switches that off.
import { type FormEvent, useState } from 'react'
import type { AppSummary, Call, Key, Usage } from './api'
import { CallsChart, CostChart, SpeedChart } from './charts'
import { count, day, money, speed, statusAdvice, statusWords, when } from './words'

export const link = (name: string, page = '') => `#/${encodeURIComponent(name)}${page && `/${page}`}`

type State = 'clear' | 'caution' | 'danger'

/** A railway signal arm. Raised means go. The logo has no state and stays red. */
export function Signal({ state, size = 64 }: { state?: State; size?: number }) {
  const tilt = { clear: -38, caution: -22, danger: 0, logo: -35 }[state ?? 'logo']
  return (
    <svg className={`signal ${state ?? 'logo'}`} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
      <g className="post">
        <rect x="12" y="14" width="7" height="44" rx="1.5" />
        <rect x="6" y="55" width="19" height="6" rx="1.5" />
      </g>
      <g transform={`rotate(${tilt} 15.5 30)`}>
        <path className="arm" d="M15.5 23H55L51 30L55 37H15.5Z" />
        <path className="stripe" d="M40 23H45L41 30L45 37H40L36 30Z" />
      </g>
      <circle className="post" cx="15.5" cy="30" r="6" />
    </svg>
  )
}

export function Overview({ apps }: { apps: AppSummary[] }) {
  if (!apps.length) {
    return (
      <section className="empty">
        <h1>No apps yet</h1>
        <p>Add one on the server, then make its key here.</p>
        <pre>docker compose exec signalbox python -m signalbox.admin create-app leadscout --model openai/gpt-oss-120b</pre>
      </section>
    )
  }
  return (
    <>
      <h1>Your apps today</h1>
      <ul className="apps">{apps.map((app) => <AppRow key={app.name} app={app} />)}</ul>
      <p className="note">A day starts at midnight in India, when the daily limits reset.</p>
    </>
  )
}

function AppRow({ app }: { app: AppSummary }) {
  const { today, limits, trouble, on_backup: onBackup } = app
  const used = Math.min(100, Math.round((100 * today.calls) / limits.requests_per_day))
  return (
    <li>
      <Signal state={trouble ? 'danger' : onBackup ? 'caution' : 'clear'} />
      <div>
        <h2><a href={link(app.name)}>{app.name}</a></h2>
        <p className="models">{app.models.join(', ')}</p>
        <p className="models">{app.backup_model ? `Backup: ${app.backup_model}` : 'No backup model'}</p>
        {trouble && (
          <p className="trouble" role="alert">
            <strong>{trouble.status === 'limit_reached' ? 'This app has reached its own limit.' : 'Calls are failing.'}</strong>{' '}
            The last {trouble.failed_in_a_row} calls failed, most recently at {when(trouble.last_at)}.{' '}
            {statusWords(trouble.status)}. {statusAdvice(trouble.status)}
          </p>
        )}
        {onBackup && (
          <p className="notice" role="status">
            <strong>The backup model answered the last call</strong> at {when(onBackup.at)}. {onBackup.main}:{' '}
            {statusWords(onBackup.reason)}. {statusAdvice(onBackup.reason)}
          </p>
        )}
        <dl className="facts">
          <div><dt>Calls</dt><dd>{count(today.calls)} <small>limit {count(limits.requests_per_day)}</small></dd>
            <dd className="bar" aria-hidden="true"><span className="used" style={{ width: `${used}%` }} /></dd></div>
          <div><dt>Failed</dt><dd>{count(today.errors)}</dd></div>
          <div><dt>Tokens</dt><dd>{count(today.tokens)} <small>limit {count(limits.tokens_per_day)}</small></dd></div>
          <div><dt>Cost, estimated at list price</dt><dd>{money(today.cost_usd)} <small>limit {money(limits.cost_per_day_usd)}</small></dd></div>
        </dl>
        <p className="note">{app.last_call_at ? `Last call at ${when(app.last_call_at)}` : 'No calls yet'}</p>
      </div>
    </li>
  )
}

function Reasons({ title, rows, none }: { title: string; rows: Usage['problems']; none: string }) {
  return (
    <>
      <h3>{title}</h3>
      {rows.length ? <ul>{rows.map((r) => <li key={r.status}><b>{count(r.calls)}</b> {statusWords(r.status)}</li>)}</ul> : <p>{none}</p>}
    </>
  )
}

export function UsageView({ name, days, usage }: { name: string; days: string; usage: Usage }) {
  const { total } = usage
  const recent = days === '90' ? ', last 30 days' : ''
  const time = (ms: number | null) => (ms !== null ? speed(ms) : total.calls ? <small>Not kept for {days} days</small> : 'None yet')
  return (
    <>
      <nav className="choices" aria-label="Period">
        {['7', '30', '90'].map((d) => (
          <a key={d} href={link(name, d)} aria-current={d === days ? 'true' : undefined}>{d} days</a>
        ))}
      </nav>
      <dl className="facts totals">
        <div><dt>Calls</dt><dd>{count(total.calls)}</dd></div>
        <div><dt>Failed</dt><dd>{count(total.errors)}</dd></div>
        <div><dt>Switched to backup</dt><dd>{count(total.switches)}</dd></div>
        <div><dt>Cost, estimated at list price</dt><dd>{money(total.cost_usd)}</dd></div>
        <div><dt>Typical time</dt><dd>{time(total.typical_ms)}</dd></div>
        <div><dt>Slowest 5% take over</dt><dd>{time(total.slowest_5_ms)}</dd></div>
      </dl>
      {total.calls === 0 ? <p>No calls in these {days} days.</p> : (
        <>
          <div className="charts">
            <CallsChart days={usage.days} />
            <SpeedChart days={usage.days} />
            <CostChart days={usage.days} />
            <section className="problems">
              <Reasons title={`Why calls failed${recent}`} rows={usage.problems} none="None failed." />
              <Reasons title={`Why the backup was used${recent}`} rows={usage.switch_reasons} none="It wasn’t needed." />
            </section>
          </div>
          <details>
            <summary>Show the numbers as a table</summary>
            <div className="scroll">
              <table>
                <thead><tr><th>Day</th><th>Calls</th><th>Failed</th><th>Cost</th><th>Typical time</th><th>Slowest 5%</th></tr></thead>
                <tbody>
                  {usage.days.map((d) => (
                    <tr key={d.day}>
                      <td>{day(d.day)}</td><td>{count(d.calls)}</td><td>{count(d.errors)}</td><td>{money(d.cost_usd)}</td>
                      <td>{d.typical_ms === null ? '' : speed(d.typical_ms)}</td>
                      <td>{d.slowest_5_ms === null ? '' : speed(d.slowest_5_ms)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          <p className="note">Times include calls Signalbox refused, which are quick. A day starts at midnight in India.</p>
        </>
      )}
    </>
  )
}

export function Calls({ calls }: { calls: Call[] }) {
  if (!calls.length) return <p>Nothing to show.</p>
  return (
    <div className="scroll">
      <table>
        <thead><tr><th>When</th><th>Result</th><th>Model</th><th>Time</th><th>Tokens in</th><th>Tokens out</th><th>Cost</th></tr></thead>
        <tbody>
          {calls.map((c) => (
            <tr key={c.id}>
              <td>{when(c.created_at)}</td>
              <td className={c.status === 'ok' ? 'good' : 'bad'}>
                {c.switched && c.status === 'ok' ? 'Answered by the backup' : statusWords(c.status)}
              </td>
              <td>
                {c.model ?? 'None'}
                {c.switched_from && <small className="why">{c.switched_from}: {statusWords(c.switch_reason ?? '')}</small>}
              </td>
              <td>{speed(c.total_ms)}</td>
              <td>{c.prompt_tokens === null ? '' : count(c.prompt_tokens)}</td>
              <td>{c.completion_tokens === null ? '' : count(c.completion_tokens)}</td>
              <td>{c.cost_usd === null ? '' : money(c.cost_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="note">Message and reply text is never saved, so it can’t be shown. Calls are kept for 30 days.</p>
    </div>
  )
}

export function Keys({ keys, newKey, onCreate, onRevoke }: {
  keys: Key[]; newKey?: string; onCreate: () => void; onRevoke: (id: string) => void
}) {
  const [asking, ask] = useState('')
  return (
    <>
      <p>An app sends its key with every call, and Signalbox uses it to tell which app is calling.</p>
      <button onClick={onCreate}>Create key</button>
      {newKey && (
        <div className="new-key" role="status">
          <p><strong>Copy this key now.</strong> Only a hash is saved, so it can’t be shown again.</p>
          <code>{newKey}</code>
        </div>
      )}
      {!keys.length ? <p>No keys yet.</p> : (
        <div className="scroll">
          <table>
            <thead><tr><th>Starts with</th><th>Created</th><th>State</th></tr></thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id}>
                  <td><code>{k.hint}</code></td>
                  <td>{when(k.created_at)}</td>
                  <td>
                    {k.revoked_at ? `Revoked ${when(k.revoked_at)}` : asking !== k.id ? (
                      <>Working <button className="plain" onClick={() => ask(k.id)}>Revoke</button></>
                    ) : (
                      <>Apps using it stop working at once.{' '}
                        <button className="danger" onClick={() => { ask(''); onRevoke(k.id) }}>Revoke key</button>{' '}
                        <button className="plain" onClick={() => ask('')}>Keep it</button></>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}

export function SignIn({ error, onSubmit }: { error?: string; onSubmit: (email: string, password: string, code: string) => void }) {
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    onSubmit(String(form.get('email')), String(form.get('password')), String(form.get('code')))
  }
  return (
    <main className="sign-in">
      <Signal size={112} />
      <h1>Signalbox</h1>
      <form onSubmit={submit}>
        <label>Email<input name="email" type="email" autoComplete="username" required autoFocus /></label>
        <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
        <label>Code from your authenticator app<input name="code" inputMode="numeric" autoComplete="one-time-code" maxLength={7} aria-describedby="code-help" /></label>
        <p id="code-help" className="hint">Leave this empty if you haven't set one up.</p>
        {error && <p className="trouble" role="alert">{error}</p>}
        <button>Sign in</button>
      </form>
    </main>
  )
}
