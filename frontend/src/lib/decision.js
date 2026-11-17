// Labels for Decision API results (In-class Activity 3). Pure functions, unit tested.
//
// The backend already matched the returned choice to its probability by value; these helpers only
// format. A failed request, refusal or invalid answer never reads as a returned WAIT.

export const CHOICE_LABELS = { long: 'LONG', short: 'SHORT', wait: 'WAIT' }

export const STATUS_TEXT = {
  answered: 'Answered',
  refusal: 'Refused: the model declined to answer',
  invalid_answer: 'Invalid answer: not one of the allowed choices',
  timeout: 'Timed out: no answer',
  provider_error: 'Provider error: no answer',
  not_configured: 'Not configured: OPENAI_API_KEY is missing from .env',
  invalid_input: 'Not sent: the capture could not be used',
}

export function fmtProbability(p) {
  return typeof p === 'number' && Number.isFinite(p) ? p.toFixed(2) : 'unavailable'
}

// "WAIT (probability: 0.85)" for an answer; the status text for anything else.
export function decisionLabel(d) {
  if (!d) return ''
  if (d.status !== 'answered' || !d.choice) return STATUS_TEXT[d.status] || `No answer (${d.status})`
  const name = CHOICE_LABELS[d.choice] || String(d.choice).toUpperCase()
  return `${name} (probability: ${fmtProbability(d.choice_probability)})`
}

// Probability rows in the order of the question's choices, each matched by value; values the model
// returned that are not in the question are listed after them, never dropped.
export function probabilityRows(d) {
  const returned = Array.isArray(d?.probabilities) ? d.probabilities : []
  if (!returned.length) return [] // nothing returned (failed request, refusal): no table, not "unavailable" rows
  const order = (d?.question?.choices || []).map((c) => c.value)
  const byValue = new Map(returned.map((p) => [p.value, p.probability]))
  const rows = order.map((v) => ({ value: v, probability: byValue.has(v) ? byValue.get(v) : null, selected: v === d?.choice }))
  for (const p of returned) {
    if (!order.includes(p.value)) rows.push({ value: p.value, probability: p.probability, selected: p.value === d?.choice })
  }
  return rows
}

// Chart marker for an answered decision, placed on the last completed candle of its capture.
export function decisionMarker(d, colors) {
  if (d?.status !== 'answered' || d.cutoff_start_ms == null) return null
  const text = `${CHOICE_LABELS[d.choice] || d.choice} ${fmtProbability(d.choice_probability)}`
  const time = d.cutoff_start_ms / 1000
  if (d.choice === 'long') return { time, position: 'belowBar', color: colors.bull, shape: 'arrowUp', text }
  if (d.choice === 'short') return { time, position: 'aboveBar', color: colors.bear, shape: 'arrowDown', text }
  return { time, position: 'belowBar', color: colors.ink3, shape: 'circle', text }
}
