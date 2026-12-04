// Part 4.3 (course prompt 13): two-way voice about one recorded decision, OpenAI GPT-Live over WebRTC.
// Sequence (provider guide): microphone track + "oai-events" data channel, then the SDP offer, wait for ICE
// gathering, POST the offer and decision ID to FastAPI, apply the SDP answer, wait for session.started. End sends
// session.close and waits for session.closed; every exit path releases the microphone and closes the connection.

/**
 * @param {{ decisionId: number, onState: (s: string, detail?: string) => void,
 *           onTranscript: (role: 'user'|'assistant', text: string) => void,
 *           onMic: (active: boolean) => void, audio: HTMLAudioElement }} opts
 */
export class VoiceSession {
  constructor(opts) {
    this.o = opts
    this.peer = null
    this.events = null
    this.mic = null
    this.ready = false
    this.closed = false
    this.closeTimer = null
  }

  async start() {
    this.o.onState('connecting', 'Requesting the microphone…')
    try {
      this.mic = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (err) {
      this.o.onState('failed', `Microphone unavailable: ${err?.name === 'NotAllowedError' ? 'permission denied' : err?.message || err}`)
      this.cleanup()
      return
    }
    this.o.onMic(true)
    try {
      const peer = new RTCPeerConnection()
      this.peer = peer
      peer.addEventListener('track', (e) => {
        this.o.audio.srcObject = new MediaStream([e.track])
        this.o.audio.play().catch(() => this.o.onState('connected', 'Press play on the audio control to hear the answer.'))
      })
      peer.addEventListener('connectionstatechange', () => {
        if (['failed', 'disconnected'].includes(peer.connectionState) && !this.closed) {
          this.o.onState('failed', `Connection ${peer.connectionState}.`)
          this.cleanup()
        }
      })
      for (const track of this.mic.getAudioTracks()) peer.addTrack(track, this.mic)
      this.events = peer.createDataChannel('oai-events') // before the offer
      this.events.addEventListener('message', ({ data }) => this._event(data))
      this.events.addEventListener('close', () => {
        if (!this.closed) { this.o.onState('ended', 'Disconnected.'); this.cleanup() }
      })
      const offer = await peer.createOffer()
      await peer.setLocalDescription(offer)
      await this._iceComplete(peer)
      this.o.onState('connecting', 'Starting the GPT-Live session…')
      const res = await fetch('/api/voice/sessions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ decision_id: this.o.decisionId, sdp: peer.localDescription.sdp }),
      })
      const body = await res.json().catch(() => ({}))
      if (!res.ok) throw new Error(body?.detail?.message || body?.detail || `HTTP ${res.status}`)
      if (this.closed) return
      await peer.setRemoteDescription({ type: 'answer', sdp: body.sdp })
      this.o.onState('connecting', `Session ${body.session_id} created; waiting for session.started…`)
    } catch (err) {
      this.o.onState('failed', `Voice session failed: ${err?.message || err}`)
      this.cleanup()
    }
  }

  _iceComplete(peer) {
    if (peer.iceGatheringState === 'complete') return Promise.resolve()
    return new Promise((resolve, reject) => {
      const t = setTimeout(() => { peer.removeEventListener('icegatheringstatechange', on); reject(new Error('timed out gathering ICE candidates')) }, 10000)
      function on() {
        if (peer.iceGatheringState !== 'complete') return
        clearTimeout(t)
        peer.removeEventListener('icegatheringstatechange', on)
        resolve()
      }
      peer.addEventListener('icegatheringstatechange', on)
    })
  }

  _event(data) {
    let e
    try { e = JSON.parse(data) } catch { return }
    if (e.type === 'session.started') {
      this.ready = true
      this.o.onState('connected', 'Connected. Speak now; the microphone is live.')
    } else if (e.type === 'session.input_transcript.delta') {
      this.o.onTranscript('user', e.delta)
    } else if (e.type === 'session.output_transcript.delta') {
      this.o.onTranscript('assistant', e.delta)
    } else if (e.type === 'session.closed') {
      this.o.onState('ended', 'Conversation ended.')
      this.cleanup()
    } else if (e.type === 'error') {
      this.o.onState(this.ready ? 'connected' : 'failed', `Provider error: ${e.error?.message || 'unknown'}`)
    }
  }

  end() {
    if (this.ready && this.events?.readyState === 'open') {
      this.o.onState('ending', 'Finishing the conversation…')
      this.events.send(JSON.stringify({ type: 'session.close' }))
      this.closeTimer = setTimeout(() => { this.o.onState('ended', 'Ended (no session.closed event received).'); this.cleanup() }, 15000)
    } else {
      this.o.onState('ended', 'Voice stopped.')
      this.cleanup()
    }
  }

  cleanup() {
    this.closed = true
    clearTimeout(this.closeTimer)
    this.mic?.getTracks().forEach((t) => t.stop())
    this.mic = null
    this.o.onMic(false)
    const ev = this.events
    this.events = null
    try { ev?.close() } catch { /* already closed */ }
    try { this.peer?.close() } catch { /* already closed */ }
    this.peer = null
    if (this.o.audio) this.o.audio.srcObject = null
    this.ready = false
  }
}
