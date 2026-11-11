import { describe, expect, it } from 'vitest'
import { applyCandles, applySnapshot, createView, isCurrent, nextSub, sortedCandles, updateOffset } from './protocol.js'

const candle = (startMs, close, extra = {}) => ({
  timestamp: new Date(startMs).toISOString(),
  open: 100, high: 101, low: 99, close, volume: 10,
  meta: { time: startMs / 1000, start_ms: startMs, complete: false, ...extra },
})

const T0 = Date.parse('2026-11-09T15:00:00Z')

function liveView() {
  const view = createView()
  nextSub(view, { mode: 'live', symbol: 'AAPL', timeframe: '1m', policy: 'regular' })
  return view
}

describe('subscription ids', () => {
  it('drops messages from a previous symbol, timeframe or mode', () => {
    const view = liveView()
    applySnapshot(view, { type: 'snapshot', sub: 1, cursor: 5, candles: [candle(T0, 100)] })
    nextSub(view, { mode: 'live', symbol: 'MSFT', timeframe: '1m', policy: 'regular' })
    expect(applyCandles(view, { type: 'candles', sub: 1, cursor: 6, candles: [candle(T0, 999)] })).toBeNull()
    expect(applySnapshot(view, { type: 'snapshot', sub: 1, cursor: 6, candles: [] })).toBeNull()
    expect(isCurrent(view, { type: 'status' })).toBe(true) // global messages carry no sub
  })

  it('ignores increments that arrive before the snapshot of the current subscription', () => {
    const view = liveView()
    expect(applyCandles(view, { type: 'candles', sub: 1, cursor: 3, candles: [candle(T0, 1)] })).toBeNull()
  })
})

describe('snapshot then increments', () => {
  it('replaces state on snapshot and applies later increments in place', () => {
    const view = liveView()
    applySnapshot(view, { type: 'snapshot', sub: 1, cursor: 10, candles: [candle(T0, 100), candle(T0 + 60_000, 101)] })
    const r = applyCandles(view, { type: 'candles', sub: 1, cursor: 11, candles: [candle(T0 + 60_000, 102)] })
    expect(r).toEqual({ kind: 'update', changed: [T0 + 60_000], removed: [], historical: false })
    expect(sortedCandles(view).map((c) => c.close)).toEqual([100, 102])
    expect(view.cursor).toBe(11)
  })

  it('marks updates to older bars as historical (late arrival or correction)', () => {
    const view = liveView()
    applySnapshot(view, { type: 'snapshot', sub: 1, cursor: 10, candles: [candle(T0, 100), candle(T0 + 60_000, 101)] })
    const r = applyCandles(view, { type: 'candles', sub: 1, cursor: 12, candles: [candle(T0, 104.5, { revision: 1 })] })
    expect(r.historical).toBe(true)
  })

  it('rejects increments older than the snapshot boundary', () => {
    const view = liveView()
    applySnapshot(view, { type: 'snapshot', sub: 1, cursor: 10, candles: [candle(T0, 100)] })
    expect(applyCandles(view, { type: 'candles', sub: 1, cursor: 9, candles: [candle(T0, 1)] })).toBeNull()
  })

  it('removes candles the backend no longer has', () => {
    const view = liveView()
    applySnapshot(view, { type: 'snapshot', sub: 1, cursor: 1, candles: [candle(T0, 100)] })
    const r = applyCandles(view, { type: 'candles', sub: 1, cursor: 2, candles: [], removed: [T0] })
    expect(r.removed).toEqual([T0])
    expect(view.candles.size).toBe(0)
  })
})

describe('server clock offset', () => {
  it('starts from the first sample and smooths later ones', () => {
    const first = updateOffset(null, 1_000_000_000, 999_000) // server 1000 s, browser 999 s
    expect(first).toBe(1000)
    expect(updateOffset(first, 2_000_000_000, 1_999_000 + 500)).toBeCloseTo(900)
  })
})
