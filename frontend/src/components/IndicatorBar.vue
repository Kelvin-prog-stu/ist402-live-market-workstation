<template>
  <section class="ind" aria-label="Indicators">
    <form class="pair" @submit.prevent="applyPair">
      <span class="lbl">SMA crossover</span>
      <label>short <input v-model="short" type="number" min="1" step="1" aria-label="Short SMA window" /></label>
      <label>long <input v-model="long" type="number" min="1" step="1" aria-label="Long SMA window" /></label>
      <button type="submit" class="btn sm">Apply</button>
      <span class="swatch s" aria-hidden="true"></span><span class="muted tiny">SMA {{ pair.short }}</span>
      <span class="swatch l" aria-hidden="true"></span><span class="muted tiny">SMA {{ pair.long }}</span>
      <span class="muted tiny" :title="unfinishedNote">completed candles only ⓘ</span>
    </form>

    <form class="add" @submit.prevent="add">
      <span class="lbl">Indicators</span>
      <select v-model="type" aria-label="Indicator type">
        <option v-for="t in types" :key="t.type" :value="t.type">{{ t.label }}</option>
      </select>
      <input v-model="name" maxlength="40" placeholder="Name, e.g. Range 2" aria-label="Indicator name" />
      <label>window <input v-model="window" type="number" step="1" aria-label="Indicator window" /></label>
      <button type="submit" class="btn sm">Add</button>
      <span v-for="c in configs" :key="c.config_id" class="chip-ind" :title="`${c.type}, window ${c.settings.window}`">
        {{ c.name }} <span class="muted tiny">{{ c.type }} {{ c.settings.window }}</span>
        <button type="button" class="x" :aria-label="`Remove ${c.name}`" @click="remove(c)">✕</button>
      </span>
    </form>
    <p v-if="error" class="err" role="alert">{{ error }}</p>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ApiError, getJSON, postJSON } from '../lib/api.js'

const props = defineProps({ pair: { type: Object, default: () => ({ short: 5, long: 20 }) } })
const emit = defineEmits(['changed'])
const unfinishedNote = 'Python averages the closes of the last N completed candles. A forming candle is not an input, so its '
  + 'value is not drawn and it cannot trigger a confirmed crossover; values appear once N completed candles exist.'

const short = ref(props.pair.short)
const long = ref(props.pair.long)
const types = ref([])
const configs = ref([])
const type = ref('range')
const name = ref('')
const window = ref(2)
const error = ref(null)

watch(() => props.pair, (p) => { short.value = p.short; long.value = p.long })

async function send(method, path, body) {
  const res = await fetch(path, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, data.detail || res.statusText)
  return data
}

async function applyPair() {
  error.value = null
  try {
    await send('PUT', '/api/chart/sma', { short: short.value, long: long.value })
    emit('changed')
  } catch (err) {
    error.value = `SMA windows not changed: ${err.message}`
  }
}

const LOAD_RETRY_MS = 3000
let retryTimer = null

// If the backend is still starting (502/503 or no connection), keep retrying until it answers,
// then clear the message, instead of leaving a stale error until the page is reloaded.
async function load() {
  clearTimeout(retryTimer)
  try {
    types.value = await getJSON('/api/indicators/types')
    configs.value = await getJSON('/api/indicators/configs')
    if (error.value?.startsWith('Indicators unavailable')) error.value = null
  } catch (err) {
    error.value = `Indicators unavailable: ${err.message} (retrying…)`
    retryTimer = setTimeout(load, LOAD_RETRY_MS)
  }
}

async function add() {
  error.value = null
  try {
    await postJSON('/api/indicators/configs', { name: name.value, type: type.value, window: window.value })
    name.value = ''
    await load()
    emit('changed')
  } catch (err) {
    // The saved indicators are untouched; the error explains what to fix.
    error.value = `Not added: ${err.message.replace(/^\d+: /, '')}`
  }
}

async function remove(c) {
  error.value = null
  try {
    await send('DELETE', `/api/indicators/configs/${c.config_id}`)
    await load()
    emit('changed')
  } catch (err) {
    error.value = err.message
  }
}

onMounted(load)
onBeforeUnmount(() => clearTimeout(retryTimer))
defineExpose({ reload: load })
</script>

<style scoped>
.ind { background: var(--surface); border-bottom: 1px solid var(--line); padding: 6px 14px; display: grid; gap: 5px; }
form { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 12px; }
.lbl { font-weight: 600; color: var(--ink-2); min-width: 92px; }
input, select { background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2); border-radius: 4px; padding: 2px 5px; font-size: 12px; }
input[type='number'] { width: 56px; }
.swatch { display: inline-block; width: 14px; height: 3px; border-radius: 2px; }
.swatch.s { background: var(--sma-short); }
.swatch.l { background: var(--sma-long); }
.tiny { font-size: 11px; }
.chip-ind { display: inline-flex; align-items: center; gap: 4px; padding: 1px 6px; border: 1px solid var(--line-2); border-radius: 999px; }
.x { background: none; border: 0; color: var(--ink-3); cursor: pointer; padding: 0 2px; }
.x:hover { color: var(--ink); }
.err { margin: 0; color: #ff9c9c; font-size: 12px; }
</style>
