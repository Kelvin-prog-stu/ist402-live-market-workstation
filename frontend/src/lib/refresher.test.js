import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createRefresher } from './refresher.js'

describe('inspector refresh while updates stream in', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('keeps refreshing when changes arrive faster than the interval (a 10x replay)', () => {
    const run = vi.fn()
    const r = createRefresher(run, 700)
    for (let t = 0; t < 3000; t += 100) {
      r.request()
      vi.advanceTimersByTime(100)
    }
    expect(run).toHaveBeenCalledTimes(4) // at 700, 1400, 2100 and 2800 ms; a debounce would give 0
  })

  it('refreshes once after the last change', () => {
    const run = vi.fn()
    const r = createRefresher(run, 700)
    r.request()
    vi.advanceTimersByTime(300)
    r.request()
    vi.advanceTimersByTime(699)
    expect(run).toHaveBeenCalledTimes(1) // the pending run (at 700 ms) covered the second change
    vi.advanceTimersByTime(1000)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('runs an immediate request on the next tick, replacing a pending one', () => {
    const run = vi.fn()
    const r = createRefresher(run, 700)
    r.request()
    r.request(0)
    vi.advanceTimersByTime(0)
    expect(run).toHaveBeenCalledTimes(1)
    vi.advanceTimersByTime(1000)
    expect(run).toHaveBeenCalledTimes(1)
  })

  it('drops a pending run when cancelled (inspector closed)', () => {
    const run = vi.fn()
    const r = createRefresher(run, 700)
    r.request()
    r.cancel()
    vi.advanceTimersByTime(1000)
    expect(run).not.toHaveBeenCalled()
  })
})
