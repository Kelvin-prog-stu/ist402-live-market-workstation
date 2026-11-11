<template>
  <nav class="watchlist" aria-label="Live watchlist">
    <span class="wl-title">{{ mode === 'replay' ? 'Live watchlist (independent of replay)' : 'Watchlist' }}</span>
    <button v-for="s in rows" :key="s.symbol" type="button" class="wl-item" :class="[`tone-${s.tone}`, { on: s.symbol === symbol }]"
      :aria-current="s.symbol === symbol ? 'true' : undefined"
      :aria-label="`${s.symbol} ${s.price ?? 'no price'}, feed ${s.text}, source age ${s.age}`"
      @click="$emit('select', s.symbol)">
      <span class="wl-sym">{{ s.symbol }}</span>
      <span class="wl-price num">{{ s.price ?? '—' }}</span>
      <span class="wl-state"><span aria-hidden="true">{{ s.glyph }}</span> {{ s.text }}</span>
      <span class="wl-age num">{{ s.age }}</span>
    </button>
  </nav>
</template>

<script setup>
import { computed } from 'vue'
import { STATE_GLYPH, STATE_TEXT, STATE_TONE, fmtAge } from '../lib/format.js'

const props = defineProps({ instruments: Array, feed: Object, symbol: String, mode: String, now: Number })
defineEmits(['select'])

const rows = computed(() => (props.instruments || []).map((i) => {
  const f = props.feed?.symbols?.[i.symbol] || {}
  const state = f.state || 'unknown'
  return {
    symbol: i.symbol,
    price: f.last_price ?? null,
    text: STATE_TEXT[state] || state,
    glyph: STATE_GLYPH[state] || '?',
    tone: STATE_TONE[state] || 'muted',
    age: f.last_source_ms ? fmtAge(props.now - f.last_source_ms) : '—',
  }
}))
</script>
