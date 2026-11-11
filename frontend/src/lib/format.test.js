import { describe, expect, it } from 'vitest'
import { ET, fmtAge, fmtDateTime, fmtTime } from './format.js'

describe('display time zone', () => {
  it('formats UTC instants in America/New_York across the DST change', () => {
    expect(fmtTime(Date.parse('2026-11-09T14:31:00Z'), ET, { seconds: false })).toBe('09:31') // EST
    expect(fmtTime(Date.parse('2026-10-30T13:30:00Z'), ET, { seconds: false })).toBe('09:30') // EDT
    expect(fmtTime(Date.parse('2026-11-09T14:31:05.123Z'), ET, { millis: true })).toBe('09:31:05.123')
    expect(fmtDateTime(Date.parse('2026-11-09T14:31:00Z'), 'UTC', { seconds: false })).toBe('Nov 9 14:31')
  })
})

describe('ages', () => {
  it('uses seconds with one decimal under ten seconds, then coarser units', () => {
    expect(fmtAge(null)).toBe('—')
    expect(fmtAge(2345)).toBe('2.3 s')
    expect(fmtAge(42_000)).toBe('42 s')
    expect(fmtAge(125_000)).toBe('2 m 05 s')
    expect(fmtAge(2 * 3_600_000 + 14 * 60_000)).toBe('2 h 14 m')
  })
})
