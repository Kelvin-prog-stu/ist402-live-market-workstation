// Pure message-handling rules for the chart view (unit-tested in protocol.test.js).
//
//  * Every subscription gets a new numeric id. Messages carrying any other
//    `sub` are stale (from a previous symbol, timeframe or mode) and are dropped.
//  * A snapshot replaces the whole candle map and sets the cursor boundary.
//  * Incremental candle messages are applied only after their snapshot and only
//    if their cursor is not behind the snapshot cursor.

export function createView() {
  return {
    sub: 0,
    mode: 'live',
    symbol: null,
    timeframe: '1m',
    policy: null,
    snapshotCursor: null,
    cursor: 0,
    candles: new Map(), // start_ms -> candle
    ready: false,
  }
}

export function nextSub(view, { mode, symbol, timeframe, policy }) {
  view.sub += 1
  view.mode = mode
  view.symbol = symbol
  view.timeframe = timeframe
  view.policy = policy
  view.ready = false
  view.snapshotCursor = null
  return view.sub
}

export function isCurrent(view, msg) {
  if (msg == null) return false
  if (msg.sub === undefined || msg.sub === null) return true // global messages (status, hello)
  return msg.sub === view.sub
}

export function applySnapshot(view, msg) {
  if (!isCurrent(view, msg) || msg.type !== 'snapshot') return null
  view.candles = new Map(msg.candles.map((c) => [c.meta.start_ms, c]))
  view.snapshotCursor = msg.cursor
  view.cursor = msg.cursor
  view.ready = true
  return { kind: 'reset', count: view.candles.size }
}

export function applyCandles(view, msg) {
  if (!isCurrent(view, msg) || msg.type !== 'candles' || !view.ready) return null
  if (view.snapshotCursor != null && msg.cursor < view.snapshotCursor) return null
  const sorted = [...view.candles.keys()]
  const lastStart = sorted.length ? Math.max(...sorted) : -Infinity
  const changed = []
  let historical = false
  for (const c of msg.candles) {
    const start = c.meta.start_ms
    if (start < lastStart) historical = true
    view.candles.set(start, c)
    changed.push(start)
  }
  const removed = []
  for (const start of msg.removed || []) {
    if (view.candles.delete(start)) removed.push(start)
  }
  view.cursor = Math.max(view.cursor, msg.cursor)
  return { kind: 'update', changed, removed, historical }
}

export function sortedCandles(view) {
  return [...view.candles.values()].sort((a, b) => a.meta.start_ms - b.meta.start_ms)
}

// Server clock offset from heartbeat messages (server_time_us), smoothed.
export function updateOffset(prev, serverUs, browserMs) {
  const sample = serverUs / 1000 - browserMs
  return prev == null ? sample : prev * 0.8 + sample * 0.2
}
