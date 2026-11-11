// Reconnecting browser WebSocket with bounded, jittered backoff and a
// heartbeat watchdog. The backend sends a status message every second; if
// nothing arrives for WATCHDOG_MS the link is treated as dead and reopened.
// The caller re-sends its subscription on every open and receives a fresh
// snapshot, so a reconnect can never leave a gap.

const WATCHDOG_MS = 5000
const BACKOFF_MAX_MS = 15000

export class LiveSocket {
  constructor(url, { onMessage, onOpen, onState }) {
    this.url = url
    this.onMessage = onMessage
    this.onOpen = onOpen
    this.onState = onState
    this.ws = null
    this.attempt = 0
    this.state = 'connecting'
    this.lastMessageAt = null
    this.nextRetryAt = null
    this.closedByUser = false
    this._timer = null
    this._watch = setInterval(() => this._watchdog(), 1000)
  }

  _set(state) {
    this.state = state
    this.onState?.(this)
  }

  connect() {
    clearTimeout(this._timer)
    this._set(this.attempt === 0 ? 'connecting' : 'reconnecting')
    let ws
    try {
      ws = new WebSocket(this.url)
    } catch (err) {
      this._schedule()
      return
    }
    this.ws = ws
    ws.onopen = () => {
      this.attempt = 0
      this.nextRetryAt = null
      this.lastMessageAt = Date.now()
      this._set('open')
      this.onOpen?.()
    }
    ws.onmessage = (ev) => {
      this.lastMessageAt = Date.now()
      let msg
      try {
        msg = JSON.parse(ev.data)
      } catch {
        return
      }
      this.onMessage?.(msg)
    }
    ws.onclose = () => {
      if (this.ws !== ws) return
      this.ws = null
      if (this.closedByUser) {
        this._set('closed')
        return
      }
      this._schedule()
    }
    ws.onerror = () => {}
  }

  _schedule() {
    this.attempt += 1
    const base = Math.min(BACKOFF_MAX_MS, 500 * 2 ** (this.attempt - 1))
    const delay = Math.round(base * (0.8 + Math.random() * 0.4))
    this.nextRetryAt = Date.now() + delay
    this._set('reconnecting')
    this._timer = setTimeout(() => this.connect(), delay)
  }

  _watchdog() {
    if (this.state === 'open' && this.lastMessageAt && Date.now() - this.lastMessageAt > WATCHDOG_MS) {
      this.ws?.close() // triggers onclose -> reconnect
    }
    this.onState?.(this)
  }

  send(obj) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(obj))
      return true
    }
    return false
  }

  close() {
    this.closedByUser = true
    clearInterval(this._watch)
    clearTimeout(this._timer)
    this.ws?.close()
  }
}

export function socketUrl() {
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${location.host}/ws`
}
