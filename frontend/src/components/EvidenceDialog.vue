<template>
  <dialog ref="dlg" class="evidence" aria-labelledby="ev-title" @close="$emit('close')">
    <header class="ev-head">
      <h2 id="ev-title">SQLite row · observations.obs_id = {{ obsId }}</h2>
      <button type="button" class="btn ghost sm" aria-label="Close" @click="dlg.close()">✕</button>
    </header>
    <div v-if="loading" class="insp-state"><span class="spinner" aria-hidden="true"></span> Reading the database…</div>
    <div v-else-if="error" class="insp-state error" role="alert">{{ error }}</div>
    <div v-else-if="data" class="ev-body">
      <p class="small">Query: <code>{{ data.sql }}</code> with <code>{{ JSON.stringify(data.params) }}</code> · file <code>{{ data.db_path }}</code></p>
      <p class="small">Independent check from <code>backend/</code>: <code>{{ data.cli }}</code></p>
      <table class="data kvtable">
        <tbody>
          <tr v-for="k in ORDER" :key="k">
            <th scope="row">{{ k }}</th>
            <td class="num" :data-field="k">{{ show(data.row[k]) }}<span v-if="NOTES[k]" class="muted small"> — {{ NOTES[k](data.row) }}</span></td>
          </tr>
        </tbody>
      </table>
      <h3>Decoded payload (as received)</h3>
      <pre class="code">{{ JSON.stringify(data.row.payload_json, null, 2) }}</pre>
      <h3>Original message (base64 protobuf PricingData)</h3>
      <pre class="code wrap">{{ data.row.payload_b64 || data.row.raw_frame || '—' }}</pre>
    </div>
  </dialog>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { getJSON } from '../lib/api.js'
import { fmtDateTime } from '../lib/format.js'

const props = defineProps({ obsId: Number, tz: String })
defineEmits(['close'])
const dlg = ref(null)
const data = ref(null)
const loading = ref(true)
const error = ref(null)

const ORDER = [
  'obs_id', 'recording_id', 'connection_id', 'provider', 'symbol', 'provider_event_id', 'provider_seq',
  'source_time_ms', 'receipt_time_us', 'recorded_at_us', 'price', 'price_raw', 'cumulative_volume', 'market_hours',
  'validity', 'invalid_reason', 'classification', 'duplicate_of', 'supersedes', 'revision', 'classification_note',
  'same_time_distinct', 'arrived_late', 'late_by_ms', 'payload_key',
]
const NOTES = {
  obs_id: () => 'local identity = ingestion sequence',
  provider_event_id: (r) => (r.provider === 'yahoo' ? 'Yahoo sends no event id' : ''),
  source_time_ms: (r) => `${data.value.row.readable.source_time_utc} (${fmtDateTime(r.source_time_ms, props.tz, { millis: true })})`,
  receipt_time_us: (r) => `${data.value.row.readable.receipt_time_utc} · lag ${data.value.row.readable.receipt_lag_ms} ms`,
  recorded_at_us: () => data.value.row.readable.recorded_at_utc,
  price_raw: () => 'protobuf float32 as decoded; price is rounded to price_hint decimals',
  cumulative_volume: () => 'Yahoo day_volume (running session total)',
}

function show(v) {
  if (v === null || v === undefined) return 'NULL'
  return String(v)
}

onMounted(async () => {
  dlg.value.showModal()
  try {
    data.value = await getJSON(`/api/observations/${props.obsId}`)
  } catch (err) {
    error.value = err.message
  } finally {
    loading.value = false
  }
})
</script>
