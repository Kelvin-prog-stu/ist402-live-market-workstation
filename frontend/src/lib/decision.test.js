// Fixed example decisions (constructed test data, not model output).
import { describe, expect, it } from 'vitest'
import { decisionLabel, decisionMarker, probabilityRows } from './decision.js'

const question = { choices: [{ value: 'long' }, { value: 'short' }, { value: 'wait' }] }
const colors = { bull: 'g', bear: 'r', ink3: 'x' }

describe('decision labels', () => {
  it('labels the returned choice with its own probability', () => {
    expect(decisionLabel({ status: 'answered', choice: 'wait', choice_probability: 0.85 })).toBe('WAIT (probability: 0.85)')
  })

  it('shows zero as a value and a missing probability as unavailable', () => {
    expect(decisionLabel({ status: 'answered', choice: 'long', choice_probability: 0 })).toBe('LONG (probability: 0.00)')
    expect(decisionLabel({ status: 'answered', choice: 'short', choice_probability: null })).toBe('SHORT (probability: unavailable)')
  })

  it('keeps failures and refusals distinct from a returned wait', () => {
    for (const status of ['refusal', 'invalid_answer', 'timeout', 'provider_error', 'not_configured', 'invalid_input']) {
      const label = decisionLabel({ status, choice: null })
      expect(label).not.toMatch(/WAIT/)
      expect(label.length).toBeGreaterThan(0)
    }
  })

  it('matches probability rows by value when the array order changes', () => {
    const rows = probabilityRows({
      choice: 'short',
      question,
      probabilities: [{ value: 'wait', probability: 0.2 }, { value: 'short', probability: 0.7 }, { value: 'long', probability: 0.1 }],
    })
    expect(rows.map((r) => [r.value, r.probability, r.selected])).toEqual([
      ['long', 0.1, false], ['short', 0.7, true], ['wait', 0.2, false],
    ])
  })

  it('lists an unsupported returned value instead of dropping it', () => {
    const rows = probabilityRows({ choice: null, question, probabilities: [{ value: 'hold', probability: 1 }] })
    expect(rows.at(-1)).toEqual({ value: 'hold', probability: 1, selected: false })
    expect(rows[0].probability).toBeNull()
  })

  it('shows no probability rows when nothing was returned', () => {
    expect(probabilityRows({ status: 'provider_error', choice: null, question, probabilities: null })).toEqual([])
  })

  it('marks only answered decisions, on the captured candle', () => {
    expect(decisionMarker({ status: 'answered', choice: 'long', choice_probability: 0.72, cutoff_start_ms: 60_000 }, colors))
      .toEqual({ time: 60, position: 'belowBar', color: 'g', shape: 'arrowUp', text: 'LONG 0.72' })
    expect(decisionMarker({ status: 'timeout', choice: null, cutoff_start_ms: 60_000 }, colors)).toBeNull()
  })
})
