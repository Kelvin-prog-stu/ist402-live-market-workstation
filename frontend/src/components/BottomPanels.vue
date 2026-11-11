<template>
  <section class="panels" :class="{ collapsed }" aria-label="Details">
    <div class="tabs" role="tablist" aria-label="Detail panels" @keydown="onTabKey">
      <button v-for="t in TABS" :key="t.id" type="button" role="tab" class="tab" :id="`tab-${t.id}`"
        :aria-selected="tab === t.id" :aria-controls="`panel-${t.id}`" :class="{ on: tab === t.id }"
        :tabindex="tab === t.id ? 0 : -1" @click="select(t.id)">{{ t.label }}<span v-if="t.id === 'events' && inducedCount" class="tag warn">{{ inducedCount }} induced</span></button>
      <button type="button" class="btn ghost sm collapse-btn" :aria-expanded="!collapsed" @click="collapsed = !collapsed">
        {{ collapsed ? 'Show panels ▴' : 'Hide panels ▾' }}
      </button>
    </div>

    <div v-show="!collapsed" class="panel-body">
      <div v-if="tab === 'events'" id="panel-events" role="tabpanel" aria-labelledby="tab-events" class="table-scroll">
        <table class="data">
          <thead><tr><th>time ({{ tzShort }})</th><th>event</th><th>conn</th><th>detail</th></tr></thead>
          <tbody>
            <tr v-for="(e, i) in events" :key="i" :class="{ induced: e.induced }">
              <td class="num">{{ fmtDateTime(e.at_us / 1000, tz, { millis: true }) }}</td>
              <td><span class="tag" :class="eventTone(e.kind)">{{ e.kind }}</span><span v-if="e.induced" class="tag warn">induced test</span></td>
              <td class="num">{{ e.connection_id ?? '' }}</td>
              <td class="small">{{ summary(e.detail) }}</td>
            </tr>
            <tr v-if="!events.length"><td colspan="4" class="muted">No feed events yet.</td></tr>
          </tbody>
        </table>
      </div>

      <div v-if="tab === 'obs'" id="panel-obs" role="tabpanel" aria-labelledby="tab-obs" class="table-scroll">
        <p v-if="mode === 'replay'" class="muted small">Live arrivals keep recording during replay; this list shows the live feed.</p>
        <table class="data">
          <thead><tr><th>obs</th><th>source ({{ tzShort }})</th><th>received</th><th>lag</th><th>price</th><th>running vol</th><th>hours</th><th>class</th></tr></thead>
          <tbody>
            <tr v-for="o in observations" :key="o.obs_id">
              <td><button type="button" class="link num" @click="$emit('show-obs', o.obs_id)">#{{ o.obs_id }}</button></td>
              <td class="num">{{ fmtTime(o.source_time_ms, tz, { millis: true }) }}</td>
              <td class="num">{{ fmtTime(o.receipt_time_us / 1000, tz, { millis: true }) }}</td>
              <td class="num">{{ fmtAge(o.receipt_lag_ms) }}</td>
              <td class="num">{{ fmtPrice(o.price, decimals) }}</td>
              <td class="num">{{ o.cumulative_volume == null ? '—' : fmtNum(o.cumulative_volume) }}</td>
              <td>{{ o.market_hours || '' }}</td>
              <td class="small">{{ o.classification }}<span v-if="o.duplicate_of"> of #{{ o.duplicate_of }}</span><span v-if="o.arrived_late"> · late</span><span v-if="o.same_time_distinct"> · same-second</span><span v-if="o.validity !== 'valid'"> · {{ o.invalid_reason }}</span></td>
            </tr>
            <tr v-if="!observations.length"><td colspan="8" class="muted">No observations recorded for {{ symbol }} yet.</td></tr>
          </tbody>
        </table>
      </div>

      <div v-if="tab === 'diag'" id="panel-diag" role="tabpanel" aria-labelledby="tab-diag" class="diag">
        <div class="diag-col">
          <h3>Status thresholds</h3>
          <dl class="kv rows" v-if="feed">
            <div><dt>Quiet after</dt><dd>{{ feed.thresholds.quiet_after_s }} s without an update for the symbol</dd></div>
            <div><dt>Stale after</dt><dd>{{ feed.thresholds.stale_after_s }} s</dd></div>
            <div><dt>Unavailable after</dt><dd>{{ feed.thresholds.unavailable_after_s }} s disconnected</dd></div>
            <div><dt>Reconnect backoff</dt><dd>{{ feed.thresholds.backoff_initial_s }} s doubling to {{ feed.thresholds.backoff_max_s }} s</dd></div>
            <div><dt>Upstream</dt><dd>{{ feed.upstream.state }} · attempt {{ feed.upstream.attempt }} · frames {{ feed.upstream.frames_total }}</dd></div>
            <div><dt>Last error</dt><dd class="small">{{ feed.upstream.last_error || '—' }}</dd></div>
            <div><dt>Recording</dt><dd>{{ feed.recording.state }} · committed {{ feed.recording.committed }} · backlog {{ feed.recording.backlog }} · max commit {{ feed.recording.max_lag_ms.toFixed(0) }} ms</dd></div>
            <div><dt>Browser link</dt><dd>{{ link.state }} · cursor {{ cursor }}</dd></div>
          </dl>
        </div>
        <div class="diag-col">
          <h3>Induced failure tests</h3>
          <p class="small muted">These controls deliberately break one part of the pipeline so its failure handling can be observed. Every resulting feed event is labelled <span class="tag warn">induced test</span>.</p>
          <div class="test-row">
            <button type="button" class="btn" :class="{ danger: !outage }" :disabled="busy || !feed || feed.upstream.state === 'off'" @click="toggle('/api/admin/outage', !outage)">
              {{ outage ? 'End induced upstream outage' : 'Induce upstream outage' }}
            </button>
            <span class="small">Closes the real Yahoo socket; reconnects target an unreachable local port until ended. Backend and browser stay connected.</span>
          </div>
          <div class="test-row">
            <button type="button" class="btn" :class="{ danger: !recFail }" :disabled="busy || !feed || feed.recording.state === 'off'" @click="toggle('/api/admin/recording-failure', !recFail)">
              {{ recFail ? 'End induced recording failure' : 'Induce recording failure' }}
            </button>
            <span class="small">Makes the SQLite writer read-only so inserts really fail; arrivals wait in a backlog and are written in order afterwards.</span>
          </div>
          <p v-if="msg" class="small" role="status">{{ msg }}</p>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { postJSON } from '../lib/api.js'
import { ET, fmtAge, fmtDateTime, fmtNum, fmtPrice, fmtTime } from '../lib/format.js'

const props = defineProps({
  symbol: String, events: Array, observations: Array, feed: Object, link: Object, mode: String, tz: String,
  cursor: Number, decimals: Number,
})
defineEmits(['show-obs'])

const TABS = [{ id: 'events', label: 'Feed events' }, { id: 'obs', label: 'Observations' }, { id: 'diag', label: 'Diagnostics & tests' }]
const tab = ref('events')
const collapsed = ref(false)
const busy = ref(false)
const msg = ref('')
const tzShort = computed(() => (props.tz === ET ? 'ET' : props.tz))
const outage = computed(() => !!props.feed?.upstream?.induced_outage)
const recFail = computed(() => !!props.feed?.recording?.induced_failure)
const inducedCount = computed(() => props.events.filter((e) => e.induced).length)

function select(id) {
  tab.value = id
  collapsed.value = false
}

// WAI-ARIA tabs pattern: Left/Right (and Home/End) move between tabs.
function onTabKey(e) {
  const keys = { ArrowRight: 1, ArrowLeft: -1, Home: -99, End: 99 }
  if (!(e.key in keys) || e.target?.getAttribute('role') !== 'tab') return
  e.preventDefault()
  const i = TABS.findIndex((t) => t.id === tab.value)
  const next = TABS[Math.min(TABS.length - 1, Math.max(0, i + keys[e.key]))]
  select(next.id)
  requestAnimationFrame(() => document.getElementById(`tab-${next.id}`)?.focus())
}

function eventTone(kind) {
  if (['unavailable', 'connect_failed', 'disconnected', 'recording_failed', 'recording_gap'].includes(kind)) return 'bad'
  if (['reconnect_scheduled', 'gap_detected'].includes(kind)) return 'warn'
  if (['connected', 'recovered', 'recording_recovered'].includes(kind)) return 'good'
  return ''
}

function summary(detail) {
  if (!detail) return ''
  return Object.entries(detail).map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ')
}

async function toggle(path, enabled) {
  busy.value = true
  msg.value = ''
  try {
    await postJSON(path, { enabled })
    msg.value = enabled ? 'Induced test started. Watch the header status and the feed events.' : 'Induced test ended.'
  } catch (err) {
    msg.value = err.message
  } finally {
    busy.value = false
  }
}
</script>
