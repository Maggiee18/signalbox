// Turns stored values into plain words.

// What each kind of failure means, and what the owner can do about it.
const STATUS = new Map<string, [string, string]>([
  ['ok', ['Answered', '']],
  ['timeout', ['The model took too long', 'It may be overloaded. Check the provider’s status page.']],
  ['unreachable', ['The provider couldn’t be reached', 'Check the server’s internet connection and the provider’s status page.']],
  ['rate_limited', ['The provider’s rate limit was reached', 'Wait for it to reset, or lower this app’s limits with set-limits.']],
  ['provider_error', ['The provider had an error', 'Check the provider’s status page.']],
  ['model_gone', ['The model is no longer offered', 'Choose another model for this app with set-models, and change it in the app’s own settings.']],
  ['key_rejected', ['The provider refused Signalbox’s key', 'Check GROQ_API_KEY in .env, then restart Signalbox.']],
  ['bad_request', ['The provider refused the request', 'Something in the app’s request isn’t accepted. Check its latest change.']],
  ['bad_reply', ['The provider sent an unreadable reply', 'Check the provider’s status page.']],
  ['limit_reached', ['The app reached its own limit', 'Calls start again when the limit resets. To raise it use set-limits.']],
  ['limits_unavailable', ['Limits couldn’t be checked', 'Redis isn’t answering, so Signalbox refuses calls. Check that it is running.']],
  ['model_not_allowed', ['The app asked for a model it may not use', 'Check the model name in the app’s settings.']],
  ['invalid_request', ['The app sent a request Signalbox doesn’t accept', 'Check the app’s latest change.']],
  ['too_large', ['The request was too large', 'Shorten the text the app sends, or raise its limit with set-limits.']],
])
export const statusWords = (status: string) => STATUS.get(status)?.[0] ?? status
export const statusAdvice = (status: string) => STATUS.get(status)?.[1] ?? ''

export const count = (n: number) => n.toLocaleString('en')

export function money(usd: number) {
  if (usd === 0) return '$0'
  if (usd < 0.0001) return 'under $0.0001'
  return `$${usd.toFixed(usd < 1 ? 4 : 2)}`
}

export const speed = (ms: number) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`)

function format(iso: string, options: Intl.DateTimeFormatOptions) {
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString('en-GB', options)
}
export const when = (iso: string) => format(iso, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
// A day from Signalbox is a date with no time, so it must not shift with the reader's time zone.
export const day = (iso: string) => format(iso, { day: 'numeric', month: 'short', timeZone: 'UTC' })
// Limits reset at midnight UTC, so Signalbox counts days that way too.
export const dayStarts = () => new Date(Date.UTC(2026, 0, 1)).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
