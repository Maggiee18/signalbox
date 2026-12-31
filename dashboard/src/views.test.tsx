import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, test } from 'vitest'
import type { AppSummary, Call, Key, Usage } from './api'
import { money, statusWords } from './words'
import { Calls, Keys, Overview, SignIn, UsageView } from './views'

const show = (el: ReactElement) => renderToStaticMarkup(el)
const NOTHING = () => {}

const app = (more: Partial<AppSummary> = {}): AppSummary => ({
  name: 'leadscout',
  models: ['openai/gpt-oss-120b'],
  limits: { requests_per_minute: 10, requests_per_day: 100, tokens_per_day: 200000, cost_per_day_usd: 1, max_input_chars: 20000 },
  today: { calls: 42, errors: 2, tokens: 9000, cost_usd: 0.0312 },
  last_call_at: '2026-12-29T10:00:00Z',
  trouble: null,
  backup_model: 'openai/gpt-oss-20b',
  on_backup: null,
  ...more,
})
const numbers = { calls: 5, errors: 1, switches: 0, prompt_tokens: 50, completion_tokens: 20, cost_usd: 0.01, typical_ms: 300, slowest_5_ms: 900 }
const usage = (more: Partial<Usage> = {}): Usage => ({
  days: [{ day: '2026-12-29', ...numbers }], total: numbers, problems: [{ status: 'timeout', calls: 1 }], switch_reasons: [], ...more,
})
const call = (more: Partial<Call> = {}): Call => ({
  id: 'c1', created_at: '2026-12-29T10:00:00Z', model: 'openai/gpt-oss-120b', status: 'ok', http_status: 200,
  prompt_tokens: 10, completion_tokens: 5, total_ms: 420, cost_usd: 0.0001, switched: false,
  switched_from: null, switch_reason: null, ...more,
})
const key = (more: Partial<Key> = {}): Key => ({ id: 'k1', hint: 'sbx_abc123', created_at: '2026-12-29T10:00:00Z', revoked_at: null, ...more })

describe('text from the database is never treated as code', () => {
  const evils = ['<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "javascript:alert('1')"]
  const pages: [string, (evil: string) => ReactElement][] = [
    ['app name', (e) => <Overview apps={[app({ name: e })]} />],
    ['model on the overview', (e) => <Overview apps={[app({ models: [e] })]} />],
    ['last call time', (e) => <Overview apps={[app({ last_call_at: e })]} />],
    ['trouble status', (e) => <Overview apps={[app({ trouble: { status: e, failed_in_a_row: 3, last_at: e } })]} />],
    ['name on the usage page', (e) => <UsageView name={e} days="7" usage={usage()} />],
    ['problem status', (e) => <UsageView name="a" days="7" usage={usage({ problems: [{ status: e, calls: 1 }] })} />],
    ['backup model', (e) => <Overview apps={[app({ backup_model: e })]} />],
    ['backup notice', (e) => <Overview apps={[app({ on_backup: { main: e, reason: e, at: e } })]} />],
    ['switch reason', (e) => <UsageView name="a" days="7" usage={usage({ switch_reasons: [{ status: e, calls: 1 }] })} />],
    ['switched call', (e) => <Calls calls={[call({ switched: true, switched_from: e, switch_reason: e })]} />],
    ['day', (e) => <UsageView name="a" days="7" usage={usage({ days: [{ ...numbers, day: e }] })} />],
    ['call model', (e) => <Calls calls={[call({ model: e })]} />],
    ['call status', (e) => <Calls calls={[call({ status: e })]} />],
    ['call time', (e) => <Calls calls={[call({ created_at: e })]} />],
    ['key hint', (e) => <Keys keys={[key({ hint: e })]} onCreate={NOTHING} onRevoke={NOTHING} />],
    ['new key', (e) => <Keys keys={[]} newKey={e} onCreate={NOTHING} onRevoke={NOTHING} />],
    ['key times', (e) => <Keys keys={[key({ created_at: e, revoked_at: e })]} onCreate={NOTHING} onRevoke={NOTHING} />],
    ['sign in error', (e) => <SignIn error={e} onSubmit={NOTHING} />],
  ]
  test.each(pages)('%s', (_, page) => {
    for (const evil of evils) {
      const html = show(page(evil))
      expect(html).not.toMatch(/<script|<img/i)
      expect(html).not.toMatch(/(href|src)="javascript:/i)
    }
  })

  test('no page file switches React\'s escaping off', () => {
    const files = import.meta.glob(['./*.ts', './*.tsx', '!./*.test.tsx'], { query: '?raw', import: 'default', eager: true })
    expect(Object.keys(files).length).toBeGreaterThan(4)
    for (const text of Object.values(files)) expect(text).not.toMatch(/dangerouslySetInnerHTML|innerHTML|\beval\(/)
  })
})

describe('overview', () => {
  test('a healthy app shows no warning', () => {
    const html = show(<Overview apps={[app()]} />)
    expect(html).toContain('leadscout')
    expect(html).not.toContain('role="alert"')
  })
  test('failing calls are said plainly, with what to do', () => {
    const html = show(<Overview apps={[app({ trouble: { status: 'key_rejected', failed_in_a_row: 4, last_at: '2026-12-29T10:00:00Z' } })]} />)
    expect(html).toContain('role="alert"')
    expect(html).toContain('last 4 calls failed')
    expect(html).toContain('GROQ_API_KEY')
  })
  test('reaching the app\'s own limit is not blamed on the model', () => {
    const html = show(<Overview apps={[app({ trouble: { status: 'limit_reached', failed_in_a_row: 3, last_at: '2026-12-29T10:00:00Z' } })]} />)
    expect(html).toContain('its own limit')
    expect(html).toContain('set-limits')
  })
  test('a retired main model is said plainly even while the backup answers', () => {
    const html = show(<Overview apps={[app({ on_backup: { main: 'openai/gpt-oss-120b', reason: 'model_gone', at: '2026-12-29T10:00:00Z' } })]} />)
    expect(html).toContain('backup model answered')
    expect(html).toContain('no longer offered')
    expect(html).toContain('set-models')
    expect(html).not.toContain('Calls are failing')
  })
  test('an app with no backup says so', () => {
    expect(show(<Overview apps={[app({ backup_model: null })]} />)).toContain('No backup model')
  })
  test('no apps yet says how to add one', () => {
    expect(show(<Overview apps={[]} />)).toContain('create-app')
  })
})

describe('the signal beside each app', () => {
  const TROUBLE = { status: 'timeout', failed_in_a_row: 3, last_at: '2026-12-29T10:00:00Z' }
  const ON_BACKUP = { main: 'openai/gpt-oss-120b', reason: 'model_gone', at: '2026-12-29T10:00:00Z' }
  const signal = (more: Partial<AppSummary>) => show(<Overview apps={[app(more)]} />).match(/class="signal (\w+)"/)?.[1]
  test('is clear, caution or danger, like a railway signal', () => {
    expect(signal({})).toBe('clear')
    expect(signal({ on_backup: ON_BACKUP })).toBe('caution')
    expect(signal({ trouble: TROUBLE })).toBe('danger')
    expect(signal({ trouble: TROUBLE, on_backup: ON_BACKUP })).toBe('danger')
  })
  test('the bar shows how much of the day\'s limit is used, and never overflows', () => {
    const width = (calls: number) => show(<Overview apps={[app({ today: { calls, errors: 0, tokens: 0, cost_usd: 0 } })]} />).match(/class="used".*?width:(\d+)%/)?.[1]
    expect(width(42)).toBe('42')
    expect(width(250)).toBe('100')
  })
})

describe('honest numbers', () => {
  test('cost is always labelled as an estimate', () => {
    expect(show(<Overview apps={[app()]} />)).toContain('estimated at list price')
    expect(show(<UsageView name="a" days="7" usage={usage()} />)).toContain('estimated at list price')
  })
  test('a speed that is not known is not shown as zero', () => {
    const html = show(<UsageView name="a" days="90" usage={usage({ total: { ...numbers, typical_ms: null, slowest_5_ms: null } })} />)
    expect(html).toContain('Not kept for 90 days')
  })
  test('small costs are not rounded to nothing', () => {
    expect(money(0)).toBe('$0')
    expect(money(0.0000421)).toBe('under $0.0001')
    expect(money(0.0312)).toBe('$0.0312')
    expect(money(12.5)).toBe('$12.50')
  })
  test('an unknown status is shown as it is', () => {
    expect(statusWords('something_new')).toBe('something_new')
    expect(statusWords('constructor')).toBe('constructor')
  })
})

test('a switched call shows which model failed and why', () => {
  const html = show(<Calls calls={[call({ model: 'b', switched: true, switched_from: 'a', switch_reason: 'timeout' })]} />)
  expect(html).toContain('Answered by the backup')
  expect(html).toContain('a: The model took too long')
})

test('a revoked key can\'t be revoked again', () => {
  expect(show(<Keys keys={[key()]} onCreate={NOTHING} onRevoke={NOTHING} />)).toContain('Revoke')
  const gone = show(<Keys keys={[key({ revoked_at: '2026-12-29T11:00:00Z' })]} onCreate={NOTHING} onRevoke={NOTHING} />)
  expect(gone).toContain('Revoked')
  expect(gone).not.toContain('Revoke</button>')
})

test('both pages say when a day starts', () => {
  expect(show(<Overview apps={[app()]} />)).toContain('A day starts at midnight in India')
  expect(show(<UsageView name="leadscout" days="7" usage={usage()} />)).toContain('A day starts at midnight in India')
})

test('sign in asks for the authenticator code, and lets a phone fill it in', () => {
  const html = show(<SignIn onSubmit={NOTHING} />)
  expect(html).toMatch(/<input[^>]*name="code"/)
  expect(html).toContain('autoComplete="one-time-code"')
})
