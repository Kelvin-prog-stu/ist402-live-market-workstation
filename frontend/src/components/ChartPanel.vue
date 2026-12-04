<template>
  <section class="chart-panel" :aria-busy="loading ? 'true' : 'false'">
    <div class="legend" aria-hidden="true">
      <template v-if="shown">
        <span class="legend-time">{{ fmtDateTime(shown.meta.start_ms, tz, { seconds: false }) }}</span>
        <span>O <b class="num">{{ fmtPrice(shown.open, decimals) }}</b></span>
        <span>H <b class="num">{{ fmtPrice(shown.high, decimals) }}</b></span>
        <span>L <b class="num">{{ fmtPrice(shown.low, decimals) }}</b></span>
        <span>C <b class="num" :class="shown.close >= shown.open ? 'up' : 'down'">{{ fmtPrice(shown.close, decimals) }}</b></span>
        <span>V <b class="num">{{ shown.volume == null ? 'unknown' : fmtNum(shown.volume) }}</b>
          <i v-if="shown.meta.volume_status !== 'derived' && shown.meta.volume_status !== 'reported'">({{ shown.meta.volume_status }})</i></span>
        <template v-if="indAt">
          <span v-for="x in indAt" :key="x.label" class="ind-v" :data-ind="x.label"><i :style="{ background: x.color }"></i>{{ x.label }}
            <b class="num">{{ x.value == null ? (shown.meta.complete ? 'warm-up' : 'n/a: forming') : Number(x.value).toFixed(x.digits) }}</b></span>
        </template>
        <span class="state" :class="shown.meta.complete ? 'complete' : 'forming'">{{ shown.meta.complete ? 'complete' : 'forming' }}</span>
        <span class="muted">{{ shown.meta.observation_count }} updates</span>
      </template>
      <span v-else class="muted">Hover a candle to read its values · click to pin it in the inspector</span>
    </div>
    <div
      ref="host"
      class="chart-host"
      tabindex="0"
      role="application"
      aria-roledescription="candlestick chart"
      :aria-label="`${timeframe} candlestick and volume chart. Left and right arrows select a candle and open the inspector. L jumps to the latest candle.`"
      @keydown="onKey"
    ></div>
    <div v-if="loading" class="overlay"><span class="spinner" aria-hidden="true"></span> Loading snapshot…</div>
    <div v-else-if="empty" class="overlay empty"><p>{{ emptyText }}</p></div>
    <button v-if="!atLatest && !empty" type="button" class="btn jump" @click="jump">Jump to latest ⇥</button>
    <div v-if="mode === 'replay'" class="watermark" aria-hidden="true">REPLAY</div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ChartAdapter } from '../lib/chart.js'
import { fmtDateTime, fmtNum, fmtPrice } from '../lib/format.js'

const props = defineProps({
  tz: String, mode: String, loading: Boolean, empty: Boolean, emptyText: String, atLatest: Boolean,
  latest: Object, hover: Object, timeframe: String, decimals: { type: Number, default: 2 },
  indicators: Object,
})
const emit = defineEmits(['hover', 'select', 'at-latest', 'move'])
const host = ref(null)
let adapter = null

const shown = computed(() => props.hover || props.latest)
// Indicator values at the candle under the pointer (or the latest): exact values from Python, rounded for display.
const indAt = computed(() => {
  const v = props.indicators
  const t = shown.value?.meta.start_ms
  if (!v || t == null) return null
  const at = (rows) => rows.find((r) => r.start_ms === t)?.value ?? null
  return [
    { label: `SMA ${v.pair.short}`, value: at(v.sma_short), color: 'var(--sma-short)', digits: 3 },
    { label: `SMA ${v.pair.long}`, value: at(v.sma_long), color: 'var(--sma-long)', digits: 3 },
    ...v.indicators.map((i) => ({ label: i.name, value: at(i.values || []), color: 'var(--ink-3)', digits: 3 })),
  ]
})

onMounted(() => {
  adapter = new ChartAdapter(host.value, {
    tz: props.tz,
    onHover: (c) => emit('hover', c),
    onClick: (c) => c && emit('select', c),
    onRangeChange: (atLatest) => emit('at-latest', atLatest),
  })
  if (import.meta.env.DEV) window.__lmwChart = adapter // debugging aid in `npm run dev` only
})
onBeforeUnmount(() => adapter?.destroy())

function onKey(e) {
  if (e.key === 'ArrowLeft') { e.preventDefault(); emit('move', -1) }
  else if (e.key === 'ArrowRight') { e.preventDefault(); emit('move', 1) }
  else if (e.key === 'Home') { e.preventDefault(); emit('move', -1e9) }
  else if (e.key === 'End') { e.preventDefault(); emit('move', 1e9) }
  else if (e.key === 'l' || e.key === 'L') { e.preventDefault(); jump() }
}

function jump() {
  adapter?.jumpToLatest()
  emit('at-latest', true)
}

defineExpose({
  setAll: (candles, opts) => { if (adapter) adapter.tz = props.tz; adapter?.setAll(candles, opts) },
  applyChanged: (changed, removed, all) => adapter?.applyChanged(changed, removed, all),
  select: (start) => adapter?.select(start),
  setDecisions: (list) => adapter?.setDecisions(list),
  setIndicators: (values) => adapter?.setIndicators(values),
  visibleFacts: () => adapter?.visibleFacts() ?? null,
  capture: () => adapter?.capture() ?? Promise.resolve(null),
  captureAt: (startMs) => adapter?.captureAt(startMs) ?? Promise.resolve(null),
})
</script>
