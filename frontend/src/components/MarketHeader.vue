<template>
  <header class="mh">
    <div class="mh-instrument">
      <label class="field">
        <span class="field-label">Instrument</span>
        <select :value="symbol" aria-label="Instrument" @change="$emit('update:symbol', $event.target.value)">
          <option v-for="i in instruments" :key="i.symbol" :value="i.symbol">{{ i.symbol }}</option>
          <option value="SAMPLE">SAMPLE · synthetic CSV</option>
        </select>
      </label>
      <div class="inst-meta">
        <div class="inst-name">{{ symbol === 'SAMPLE' ? 'Synthetic one-minute sample' : instrument?.name || '—' }}</div>
        <div class="inst-sub">{{ symbol === 'SAMPLE' ? 'Course CSV via GET /api/history (practice data, not market data)' : `Yahoo Finance stream · ${instrument?.asset_class || ''} · ${tzText}` }}</div>
      </div>
      <div class="seg" role="radiogroup" aria-label="Timeframe">
        <button v-for="tf in TIMEFRAMES" :key="tf.v" type="button" role="radio" class="seg-btn"
          :aria-checked="timeframe === tf.v" :class="{ on: timeframe === tf.v }"
          @click="$emit('update:timeframe', tf.v)">{{ tf.label }}</button>
      </div>
      <div v-if="symbol !== 'SAMPLE' && (instrument?.session_policies || []).length > 1" class="seg" role="radiogroup" aria-label="Session">
        <button v-for="p in instrument.session_policies" :key="p" type="button" role="radio" class="seg-btn"
          :aria-checked="policy === p" :class="{ on: policy === p }" :title="POLICY_HELP[p]"
          @click="$emit('update:policy', p)">{{ POLICY_LABEL[p] }}</button>
      </div>
    </div>

    <div class="mh-quote">
      <div class="mode-row">
        <span class="mode-badge" :class="mode" aria-label="Mode">{{ mode === 'replay' ? 'REPLAY' : mode === 'sample' ? 'SYNTHETIC' : 'LIVE' }}</span>
        <span v-if="mode === 'replay' && replay" class="mode-note">
          recording of {{ fmtDate(replay.from_us / 1000, tz) }} · clock {{ fmtTime(replay.clock_us / 1000, tz, { millis: true }) }}
        </span>
        <span v-else class="mode-note">{{ sessionText }}</span>
      </div>
      <div class="last" aria-live="off">
        <span class="last-price num">{{ last ? fmtPrice(last.price, decimals) : '—' }}</span>
        <span class="last-time">
          <template v-if="last">source {{ fmtTime(last.source_ms, tz, { millis: true }) }} {{ tzShort }}
            <span v-if="last.market_hours" class="tag">{{ last.market_hours }}</span>
            <span class="muted">obs #{{ last.obs_id }}</span></template>
          <template v-else>no observation yet</template>
        </span>
      </div>
      <dl class="ages">
        <div><dt>Source age</dt><dd class="num" :class="ageTone(ages.source)">{{ fmtAge(ages.source) }}</dd></div>
        <div><dt>Received</dt><dd class="num" :class="ageTone(ages.receipt)">{{ fmtAge(ages.receipt) }} ago</dd></div>
        <div><dt>Provider delay</dt><dd>unknown <span class="muted">(lag {{ lagText }})</span></dd></div>
      </dl>
    </div>

    <div class="mh-status" aria-label="Connection status">
      <StatusChip :label="mode === 'replay' ? 'Upstream (recorded)' : 'Upstream'" :state="upstreamState"
        :detail="upstreamDetail" :title="upstreamTitle" />
      <StatusChip label="Browser link" :state="link.state" :detail="linkDetail"
        title="WebSocket between this page and FastAPI. A healthy link does not mean the upstream feed is healthy." />
      <StatusChip label="Recording" :state="recState" :detail="recDetail" :title="feed?.recording?.error || ''" />
      <div v-if="mode === 'replay'" class="live-note">
        Live collector (independent): {{ STATE_TEXT[liveState] || liveState }}
      </div>
      <div class="sr-only" aria-live="assertive">{{ announce }}</div>
    </div>
  </header>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { ET, STATE_TEXT, fmtAge, fmtDate, fmtPrice, fmtTime } from '../lib/format.js'
import StatusChip from './StatusChip.vue'

const props = defineProps({
  instruments: Array, symbol: String, timeframe: String, policy: String, instrument: Object, mode: String,
  tz: String, last: Object, ages: Object, feed: Object, link: Object, replay: Object, session: Object,
})
defineEmits(['update:symbol', 'update:timeframe', 'update:policy'])

const TIMEFRAMES = [
  { v: '1m', label: '1m' }, { v: '5m', label: '5m' }, { v: '15m', label: '15m' }, { v: '1h', label: '1h' }, { v: '1d', label: '1D' },
]
const POLICY_LABEL = { regular: 'Regular', all: 'All' }
const POLICY_HELP = {
  regular: 'NYSE regular session 09:30-16:00 ET (early closes and holidays from the official calendar)',
  all: 'Every valid observation, grouped by calendar day (includes pre-market, after-hours and overnight updates)',
}
const decimals = 2
const tzShort = computed(() => (props.tz === ET ? 'ET' : props.tz))
const tzText = computed(() => (props.tz === ET ? 'times in ET (America/New_York)' : 'times in UTC'))

const sessionText = computed(() => {
  const s = props.session
  if (!s) return ''
  if (s.calendar?.startsWith('24x7')) return 'Trades 24x7 · daily candles use UTC days'
  if (s.in_regular_session) return `NYSE regular session open · closes ${fmtTime(Date.parse(s.session_close_utc), ET, { seconds: false })} ET${s.note ? ' · ' + s.note : ''}`
  return `NYSE regular session closed${s.next_open_utc ? ' · opens ' + fmtDate(Date.parse(s.next_open_utc), ET) + ' ' + fmtTime(Date.parse(s.next_open_utc), ET, { seconds: false }) + ' ET' : ''}`
})

const liveState = computed(() => props.feed?.symbols?.[props.symbol]?.state || props.feed?.upstream?.state || 'unknown')
const upstreamState = computed(() => props.ages?.state || 'unknown')
const upstreamDetail = computed(() => {
  if (props.ages?.induced) return 'INDUCED TEST'
  if (props.mode === 'replay') return 'at replay clock'
  const up = props.feed?.upstream
  if (!up) return ''
  if (up.next_retry_us && ['reconnecting', 'unavailable'].includes(upstreamState.value)) {
    const s = Math.max(0, (up.next_retry_us / 1000 - Date.now()) / 1000)
    return `retry in ${s.toFixed(0)} s`
  }
  return up.connection_id ? `conn #${up.connection_id}` : ''
})
const upstreamTitle = computed(() => {
  const th = props.feed?.thresholds
  const t = th ? `Quiet after ${th.quiet_after_s} s, stale after ${th.stale_after_s} s without an update; unavailable after ${th.unavailable_after_s} s disconnected. Silence alone is never treated as a market close.` : ''
  return [t, props.feed?.upstream?.last_error].filter(Boolean).join(' Last error: ')
})
const linkDetail = computed(() => {
  if (props.link.state === 'open') return `heartbeat ${fmtAge(props.link.heartbeatAge)}`
  if (props.link.nextRetryIn != null) return `retry in ${(props.link.nextRetryIn / 1000).toFixed(0)} s`
  return ''
})
const recState = computed(() => props.feed?.recording?.state || 'unknown')
const recDetail = computed(() => {
  const r = props.feed?.recording
  if (!r) return ''
  if (r.state === 'failed') return `backlog ${r.backlog}${r.induced_failure ? ' · INDUCED TEST' : ''}`
  if (r.state === 'off') return 'live off'
  return r.last_lag_ms != null ? `commit ${r.last_lag_ms.toFixed(0)} ms` : ''
})
const lagText = computed(() => {
  const l = props.last
  if (!l || l.receipt_us == null || l.source_ms == null) return '—'
  return fmtAge(l.receipt_us / 1000 - l.source_ms)
})
function ageTone(ms) {
  if (ms == null) return 'muted'
  const th = props.feed?.thresholds
  if (!th) return ''
  if (ms >= th.stale_after_s * 1000) return 'bad'
  if (ms >= th.quiet_after_s * 1000) return 'warn'
  return ''
}

const announce = ref('')
watch(upstreamState, (s, old) => {
  if (old && s !== old) announce.value = `Upstream feed ${STATE_TEXT[s] || s}`
})
</script>
