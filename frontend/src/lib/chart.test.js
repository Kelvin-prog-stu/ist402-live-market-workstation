import { describe, expect, it } from 'vitest'
import { revealShift } from './chart.js'

// Visible logical range of a chart showing bars 10.5 .. 30.5 (bar i spans i-0.5 .. i+0.5).
const view = { from: 10.5, to: 30.5 }

describe('keeping the selected candle on screen', () => {
  it('leaves the zoom and scroll alone when the candle is already visible', () => {
    expect(revealShift(20, view)).toBe(0)
    expect(revealShift(12, view)).toBe(0)
  })

  it('scrolls towards older bars just far enough for a candle left of the view', () => {
    expect(revealShift(4, view)).toBe(-7.5) // bar 4 ends one bar inside the new left edge (3)
  })

  it('scrolls towards newer bars for a candle right of the view', () => {
    expect(revealShift(35, view)).toBe(5.5)
  })

  it('does nothing without a candle or a visible range', () => {
    expect(revealShift(-1, view)).toBe(0)
    expect(revealShift(3, null)).toBe(0)
  })
})
