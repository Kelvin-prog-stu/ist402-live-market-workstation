<template>
  <div class="selected-wrap">
    <table class="selected-table" :aria-live="pinned ? 'polite' : 'off'">
      <caption>{{ pinned ? 'Pinned candle' : 'Latest candle' }} · {{ timeframe }} · values as shown on the chart</caption>
      <thead>
        <tr>
          <th scope="col">Start ({{ tz === 'UTC' ? 'UTC' : 'ET' }})</th>
          <th scope="col">Open</th><th scope="col">High</th><th scope="col">Low</th><th scope="col">Close</th>
          <th scope="col">Volume</th><th scope="col">Volume quality</th><th scope="col">State</th>
          <th scope="col">Updates</th><th scope="col">Coverage</th><th scope="col">Revisions</th>
        </tr>
      </thead>
      <tbody>
        <tr v-if="candle">
          <td class="num">{{ fmtDateTime(candle.meta.start_ms, tz, { seconds: false }) }}</td>
          <td class="num" data-field="open">{{ fmtPrice(candle.open, decimals) }}</td>
          <td class="num" data-field="high">{{ fmtPrice(candle.high, decimals) }}</td>
          <td class="num" data-field="low">{{ fmtPrice(candle.low, decimals) }}</td>
          <td class="num" data-field="close">{{ fmtPrice(candle.close, decimals) }}</td>
          <td class="num" data-field="volume">{{ candle.volume == null ? 'unknown' : fmtNum(candle.volume) }}</td>
          <td>{{ candle.meta.volume_status }}</td>
          <td>{{ candle.meta.complete ? 'complete' : 'forming' }}</td>
          <td class="num">{{ candle.meta.observation_count }}</td>
          <td class="num">{{ coverage }}</td>
          <td class="num">{{ candle.meta.revision }}<span v-if="candle.meta.late_revision" class="warn-text"> ({{ candle.meta.late_revision }} reordered/corrected)</span></td>
        </tr>
        <tr v-else><td colspan="11" class="muted">No candle yet.</td></tr>
      </tbody>
    </table>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { fmtDateTime, fmtNum, fmtPct, fmtPrice } from '../lib/format.js'

const props = defineProps({ candle: Object, pinned: Boolean, tz: String, decimals: Number, timeframe: String })
const coverage = computed(() => {
  const m = props.candle?.meta
  if (!m) return '—'
  const minutes = m.minutes_expected > 1 ? `${m.minutes_with_data}/${m.minutes_expected} min` : ''
  const conn = m.connected_ratio != null ? `connected ${fmtPct(m.connected_ratio)}` : ''
  return [minutes, conn].filter(Boolean).join(' · ') || '—'
})
</script>
