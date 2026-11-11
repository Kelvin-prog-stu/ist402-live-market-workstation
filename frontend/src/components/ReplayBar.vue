<template>
  <section class="replay" :class="{ active: mode === 'replay' }" aria-label="Replay controls">
    <template v-if="mode !== 'replay'">
      <span class="replay-title">Replay</span>
      <label class="field inline">
        <span class="field-label">Recording</span>
        <select v-model="recId" aria-label="Recording" @focus="loadRecordings">
          <option v-if="loadingRecs && !choices.length" :value="null">loading recordings…</option>
          <option v-else-if="loadError" :value="null">recordings unavailable ({{ loadError }})</option>
          <option v-else-if="!choices.length" :value="null">no recordings for {{ symbol }}</option>
          <option v-for="r in choices" :key="r.recording_id" :value="r.recording_id">
            #{{ r.recording_id }} · {{ fmtDate(r.first, tz) }} {{ fmtTime(r.first, tz, { seconds: false }) }}–{{ fmtTime(r.last, tz, { seconds: false }) }} · {{ r.n }} obs
          </option>
        </select>
      </label>
      <div class="seg" role="group" aria-label="Range presets">
        <button v-for="p in PRESETS" :key="p.label" type="button" class="seg-btn" :disabled="!current" @click="preset(p.minutes)">{{ p.label }}</button>
      </div>
      <template v-if="current">
        <label class="field inline range-field">
          <span class="field-label">From {{ fmtTime(fromMs, tz, { seconds: true }) }}</span>
          <input v-model.number="fromMs" type="range" :min="current.first" :max="current.last" step="1000" aria-label="Replay start" />
        </label>
        <label class="field inline range-field">
          <span class="field-label">To {{ fmtTime(toMs, tz, { seconds: true }) }}</span>
          <input v-model.number="toMs" type="range" :min="current.first" :max="current.last" step="1000" aria-label="Replay end" />
        </label>
      </template>
      <button type="button" class="btn primary" :disabled="!current || toMs <= fromMs" @click="start">▶ Start replay</button>
      <span v-if="empty" class="replay-empty" role="alert">{{ empty.message }}
        <button v-for="s in empty.suggestions.slice(0, 2)" :key="s.recording_id" type="button" class="link"
          @click="$emit('start', { from_us: s.from_us, to_us: s.to_us, speed: 1 })">use recording #{{ s.recording_id }}</button>
      </span>
    </template>

    <template v-else-if="replay">
      <span class="replay-title">REPLAY</span>
      <button type="button" class="btn sm" aria-label="Back to start" @click="$emit('control', 'seek', { to_us: replay.from_us })">⏮</button>
      <button type="button" class="btn sm primary" :aria-label="replay.playing ? 'Pause' : 'Play'" @click="$emit('control', replay.playing ? 'pause' : 'play')">{{ replay.playing ? '⏸ Pause' : '▶ Play' }}</button>
      <button type="button" class="btn sm" aria-label="Step to next arrival" @click="$emit('control', 'step')">⏭ Step</button>
      <label class="field inline">
        <span class="field-label">Speed</span>
        <select :value="replay.speed" aria-label="Replay speed" @change="$emit('control', 'speed', { speed: Number($event.target.value) })">
          <option v-for="s in SPEEDS" :key="s" :value="s">{{ s }}×</option>
        </select>
      </label>
      <label class="field inline seek">
        <span class="field-label">Seek</span>
        <input type="range" :min="replay.from_us" :max="replay.to_us" step="1000000" :value="replay.clock_us"
          aria-label="Replay position" @change="$emit('control', 'seek', { to_us: Number($event.target.value) })" />
      </label>
      <span class="replay-clock num">
        {{ fmtTime(replay.clock_us / 1000, tz, { millis: true }) }} {{ tz === 'UTC' ? 'UTC' : 'ET' }}
        <span class="muted">· {{ fmtDate(replay.clock_us / 1000, tz) }} · {{ replay.released }}/{{ replay.total }} arrivals · cursor {{ replay.cursor }}<span v-if="replay.done"> · end of range</span></span>
      </span>
      <span class="muted small" v-if="replay.recording">rec #{{ replay.recording.recording_id }} · {{ replay.recording.provenance }} · {{ replay.recording.aggregation_version }}</span>
      <span v-if="lastEvent" class="tag" :class="{ warn: lastEvent.induced }">{{ lastEvent.kind }}{{ lastEvent.induced ? ' (induced test)' : '' }}</span>
      <button type="button" class="btn sm" @click="$emit('live')">Return to live</button>
    </template>
    <template v-else>
      <span class="replay-title">REPLAY</span>
      <span v-if="empty" class="replay-empty" role="alert">{{ empty.message }}</span>
      <span v-else class="muted"><span class="spinner" aria-hidden="true"></span> Loading recording…</span>
      <button type="button" class="btn sm" @click="$emit('live')">Return to live</button>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { getJSON } from '../lib/api.js'
import { fmtDate, fmtTime } from '../lib/format.js'

const props = defineProps({ mode: String, symbol: String, replay: Object, empty: Object, tz: String, events: Array })
const emit = defineEmits(['start', 'control', 'live'])

const SPEEDS = [0.5, 1, 2, 5, 10, 30, 60]
const PRESETS = [{ label: 'Last 5 min', minutes: 5 }, { label: 'Last 15 min', minutes: 15 }, { label: 'Last hour', minutes: 60 }, { label: 'Whole', minutes: null }]
const recordings = ref([])
const loadingRecs = ref(false)
const loadError = ref('')
const recId = ref(null)
const fromMs = ref(0)
const toMs = ref(0)

const choices = computed(() => recordings.value.flatMap((r) => {
  const s = r.per_symbol.find((p) => p.symbol === props.symbol)
  return s ? [{ recording_id: r.recording_id, first: s.first_receipt_us / 1000, last: s.last_receipt_us / 1000, n: s.n }] : []
}))
const current = computed(() => choices.value.find((c) => c.recording_id === recId.value) || null)
const lastEvent = computed(() => (props.events?.length ? props.events[props.events.length - 1] : null))

async function loadRecordings() {
  loadingRecs.value = true
  loadError.value = ''
  try {
    recordings.value = await getJSON('/api/recordings')
  } catch (err) {
    recordings.value = []
    loadError.value = err.message
  } finally {
    loadingRecs.value = false
  }
  if (!current.value && choices.value.length) {
    recId.value = choices.value[0].recording_id
  }
}

// A live recording keeps growing, so a preset re-reads the recordings first; otherwise "Last 5 min"
// would end where the list stood when the page loaded.
async function preset(minutes) {
  await loadRecordings()
  applyPreset(minutes)
}

function applyPreset(minutes) {
  const c = current.value
  if (!c) return
  toMs.value = c.last
  fromMs.value = minutes == null ? c.first : Math.max(c.first, c.last - minutes * 60_000)
}

// Keyed on the id: `current` is a new object after every reload, and re-applying the default
// range on each reload would discard the user's own range.
watch(() => current.value?.recording_id, (id) => {
  if (id != null) applyPreset(15)
})
watch(() => props.symbol, () => {
  recId.value = null
  loadRecordings()
})

async function start() {
  // An end handle left at the right edge means "up to the latest arrival": extend it to now.
  const atEnd = current.value != null && toMs.value >= current.value.last
  await loadRecordings()
  if (atEnd && current.value) toMs.value = current.value.last
  emit('start', { from_us: Math.round(fromMs.value * 1000), to_us: Math.round(toMs.value * 1000) + 1_000_000, speed: 1, autoplay: true })
}

onMounted(loadRecordings)
</script>
