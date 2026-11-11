// Formatting helpers. All inputs are UTC epoch milliseconds; display time zone is explicit.

export const ET = 'America/New_York'
const cache = new Map()

function dtf(tz, opts) {
  const key = tz + JSON.stringify(opts)
  if (!cache.has(key)) {
    cache.set(key, new Intl.DateTimeFormat('en-US', { timeZone: tz, hourCycle: 'h23', ...opts }))
  }
  return cache.get(key)
}

export function fmtTime(ms, tz = ET, { seconds = true, millis = false } = {}) {
  if (ms == null) return '—'
  const base = dtf(tz, { hour: '2-digit', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}) }).format(ms)
  return millis ? `${base}.${String(Math.floor(ms % 1000)).padStart(3, '0')}` : base
}

export function fmtDateTime(ms, tz = ET, opts = {}) {
  if (ms == null) return '—'
  return `${dtf(tz, { month: 'short', day: 'numeric' }).format(ms)} ${fmtTime(ms, tz, opts)}`
}

export function fmtDate(ms, tz = ET) {
  if (ms == null) return '—'
  return dtf(tz, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' }).format(ms)
}

export function fmtIso(ms) {
  return ms == null ? '—' : new Date(ms).toISOString()
}

export function tzLabel(tz) {
  return tz === ET ? 'ET · America/New_York' : tz
}

export function fmtAge(ms) {
  if (ms == null || Number.isNaN(ms)) return '—'
  if (ms < 0) ms = 0
  if (ms < 10_000) return `${(ms / 1000).toFixed(1)} s`
  if (ms < 60_000) return `${Math.round(ms / 1000)} s`
  if (ms < 3_600_000) {
    const m = Math.floor(ms / 60_000)
    const s = Math.floor((ms % 60_000) / 1000)
    return `${m} m ${String(s).padStart(2, '0')} s`
  }
  if (ms < 86_400_000) {
    const h = Math.floor(ms / 3_600_000)
    return `${h} h ${String(Math.floor((ms % 3_600_000) / 60_000)).padStart(2, '0')} m`
  }
  return `${Math.floor(ms / 86_400_000)} d ${Math.floor((ms % 86_400_000) / 3_600_000)} h`
}

export function fmtPrice(v, decimals = 2) {
  return v == null ? '—' : Number(v).toFixed(decimals)
}

export function fmtNum(v) {
  return v == null ? '—' : Number(v).toLocaleString('en-US')
}

export function fmtPct(v) {
  return v == null ? '—' : `${Math.round(v * 100)}%`
}

export const STATE_TEXT = {
  connecting: 'Connecting',
  receiving: 'Receiving',
  quiet: 'Quiet',
  stale: 'Stale',
  reconnecting: 'Reconnecting',
  unavailable: 'Unavailable',
  off: 'Live off',
  stopped: 'Stopped',
  unknown: 'Unknown',
  open: 'Connected',
  closed: 'Closed',
  ok: 'Recording',
  lagging: 'Lagging',
  failed: 'Recording failed',
}

// Shape + text cue for each state, so status never depends on colour alone.
export const STATE_GLYPH = {
  connecting: '◌',
  receiving: '●',
  quiet: '◐',
  stale: '○',
  reconnecting: '↻',
  unavailable: '✕',
  off: '–',
  stopped: '■',
  unknown: '?',
  open: '●',
  closed: '✕',
  ok: '●',
  lagging: '◐',
  failed: '⚠',
}

export const STATE_TONE = {
  connecting: 'info',
  receiving: 'good',
  quiet: 'warn',
  stale: 'warn',
  reconnecting: 'warn',
  unavailable: 'bad',
  off: 'muted',
  stopped: 'muted',
  unknown: 'muted',
  open: 'good',
  closed: 'bad',
  ok: 'good',
  lagging: 'warn',
  failed: 'bad',
}

export const FLAG_TEXT = {
  late_arrival_included: 'Includes an observation that arrived after a later one (applied by source time).',
  same_time_distinct: 'Two different messages shared one source timestamp; both kept, ordered by arrival.',
  gap_allocated: 'No running-volume update in the previous minute, so earlier shares were counted here.',
  counter_regression: 'The running volume total fell (reset or provider correction); volume unknown.',
  correction_applied: 'A provider-identified correction replaced an earlier observation.',
  calendar_unverified: 'The exchange holiday calendar is not verified for this date.',
}

export const VOLUME_STATUS_TEXT = {
  derived: 'Derived from running session volume',
  reported: 'Reported per bar by the source',
  partial: 'Partial: some minutes have unknown volume (lower bound)',
  unknown: 'Unknown',
}
