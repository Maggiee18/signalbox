// Talks to Signalbox. The session cookie travels by itself and can't be read here. Changes also carry the CSRF token.

export type Limits = Record<'requests_per_minute' | 'requests_per_day' | 'tokens_per_day' | 'cost_per_day_usd' | 'max_input_chars', number>
export type AppSummary = {
  name: string
  models: string[]
  backup_model: string | null
  limits: Limits
  today: { calls: number; errors: number; tokens: number; cost_usd: number }
  last_call_at: string | null
  trouble: { status: string; failed_in_a_row: number; last_at: string } | null
  on_backup: { main: string; reason: string; at: string } | null
}
export type Numbers = {
  calls: number; errors: number; switches: number; prompt_tokens: number; completion_tokens: number
  cost_usd: number; typical_ms: number | null; slowest_5_ms: number | null
}
export type Day = Numbers & { day: string }
type Reason = { status: string; calls: number }
export type Usage = { days: Day[]; total: Numbers; problems: Reason[]; switch_reasons: Reason[] }
export type Call = {
  id: string; created_at: string; model: string | null; status: string; http_status: number
  prompt_tokens: number | null; completion_tokens: number | null; total_ms: number; cost_usd: number | null; switched: boolean
  switched_from: string | null; switch_reason: string | null
}
export type Key = { id: string; hint: string; created_at: string; revoked_at: string | null }
export type Session = { email: string; csrf_token: string }

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message)
  }
}

let csrf = ''

async function send<T>(method: string, path: string, body?: unknown): Promise<T> {
  let reply: Response
  try {
    reply = await fetch(`/api${path}`, {
      method,
      headers: {
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...(method === 'GET' ? {} : { 'X-CSRF-Token': csrf }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, "Can't reach Signalbox. Check that it is running.")
  }
  const data = await reply.json().catch(() => null)
  if (!reply.ok) throw new ApiError(reply.status, data?.error?.message ?? 'Signalbox had a problem. Try again.')
  return data as T
}

const remember = (session: Session) => {
  csrf = session.csrf_token
  return session
}
const at = (name: string) => `/apps/${encodeURIComponent(name)}`

export const api = {
  session: () => send<Session>('GET', '/session').then(remember),
  signIn: (email: string, password: string, code: string) => send<Session>('POST', '/login', { email, password, code }).then(remember),
  signOut: () => send('POST', '/logout'),
  apps: () => send<{ apps: AppSummary[] }>('GET', '/apps').then((r) => r.apps),
  usage: (name: string, days: string) => send<Usage>('GET', `${at(name)}/usage?days=${days}`),
  calls: (name: string, failed: boolean, before = '') =>
    send<{ calls: Call[]; next: string | null }>('GET', `${at(name)}/calls?failed=${failed}&before=${encodeURIComponent(before)}`),
  keys: (name: string) => send<{ keys: Key[] }>('GET', `${at(name)}/keys`).then((r) => r.keys),
  createKey: (name: string) => send<{ id: string; key: string }>('POST', `${at(name)}/keys`),
  revokeKey: (name: string, id: string) => send('DELETE', `${at(name)}/keys/${encodeURIComponent(id)}`),
}
