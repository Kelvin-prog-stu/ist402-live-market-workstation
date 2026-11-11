<template>
  <div class="chip" :class="`tone-${tone}`" :title="title || undefined">
    <span class="chip-glyph" aria-hidden="true">{{ glyph }}</span>
    <span class="chip-label">{{ label }}</span>
    <span class="chip-state">{{ text }}</span>
    <span v-if="detail" class="chip-detail">{{ detail }}</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { STATE_GLYPH, STATE_TEXT, STATE_TONE } from '../lib/format.js'

const props = defineProps({
  label: { type: String, required: true },
  state: { type: String, default: 'unknown' },
  detail: { type: String, default: '' },
  title: { type: String, default: '' },
  textOverride: { type: String, default: '' },
})
const text = computed(() => props.textOverride || STATE_TEXT[props.state] || props.state)
const glyph = computed(() => STATE_GLYPH[props.state] || '?')
const tone = computed(() => STATE_TONE[props.state] || 'muted')
</script>
