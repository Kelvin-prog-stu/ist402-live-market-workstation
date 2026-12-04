<template>
  <section class="bot" aria-labelledby="bot-title">
    <header class="b-head">
      <h2 id="bot-title">AI trading bot <span class="muted small">SMA crossover + model decision · simulated paper orders only</span></h2>
      <label class="small acct">Bot account
        <select v-model.number="accountId" aria-label="Bot account">
          <option v-for="a in accounts" :key="a.account_id" :value="a.account_id">{{ a.name }} ({{ a.kind }})</option>
        </select>
      </label>
    </header>

    <div class="controls">
      <button type="button" class="btn sm primary" :disabled="!canAsk" data-action="ask-trade" @click="ask">
        {{ busy ? 'Asking…' : 'Ask about chart' }}
      </button>
      <label class="small">Buy <input v-model.number="cfg.buy_quantity" type="number" min="1" step="1" aria-label="Bot buy quantity" :disabled="bot?.enabled" /></label>
      <label class="small">Sell <input v-model.number="cfg.sell_quantity" type="number" min="1" step="1" aria-label="Bot sell quantity" :disabled="bot?.enabled" /></label>
      <button v-if="!bot?.enabled" type="button" class="btn sm" :disabled="!canAutomate" data-action="bot-start" @click="setEnabled(true)">Start paper automation</button>
      <button v-else type="button" class="btn sm danger" data-action="bot-stop" @click="setEnabled(false)">Stop paper automation</button>
      <span class="small" :class="bot?.enabled ? 'on' : 'muted'" data-field="bot-state">
        {{ bot?.enabled ? `Automation ON for ${bot.symbol} (1m): one reviewed decision per completed candle` : 'Automation off' }}
      </span>
      <span v-if="cycleNote" class="small muted" data-field="bot-cycle">{{ cycleNote }}</span>
    </div>
    <p v-if="disabledReason" class="small muted">{{ disabledReason }}</p>
    <div class="voice" aria-label="Voice about a decision">
      <span class="small"><b>🎙 Voice</b> {{ selected ? `about decision #${selected.decision_id}` : '— select a decision below' }}</span>
      <button v-if="!voice.active" type="button" class="btn sm" data-action="voice-start" :disabled="!selected" @click="startVoice">Start voice</button>
      <button v-else type="button" class="btn sm danger" data-action="voice-end" @click="endVoice">End voice</button>
      <span class="small" :class="voice.mic ? 'mic' : 'muted'" data-field="mic">{{ voice.mic ? '● microphone on' : 'microphone off' }}</span>
      <span class="small" data-field="voice-status">{{ voice.status }}</span>
      <audio ref="audioEl" class="audio" controls aria-label="Voice answer audio"></audio>
      <div v-if="voice.lines.length" class="transcript small" aria-live="polite">
        <div v-for="(l, i) in voice.lines" :key="i"><b>{{ l.role === 'user' ? 'You' : 'Voice' }}:</b> {{ l.text }}</div>
      </div>
    </div>
    <p v-if="error" class="small err" role="alert" data-field="bot-error">{{ error }}</p>

    <div class="cols">
      <div>
        <h3>Decisions ({{ decisions.length }})</h3>
        <div class="table-scroll">
          <table>
            <thead><tr><th>#</th><th>Candle (UTC)</th><th>Kind</th><th>Proposal</th><th>Review</th><th>Checks</th><th>Bot</th></tr></thead>
            <tbody>
              <tr v-for="d in decisions" :key="d.decision_id" :class="{ sel: selected?.decision_id === d.decision_id }"
                :data-decision="d.decision_id" tabindex="0" @click="selectId(d.decision_id)" @keydown.enter="selectId(d.decision_id)">
                <td>{{ d.decision_id }}</td>
                <td>{{ hm(d.candle_start_ms) }}</td>
                <td>{{ d.purpose === 'automation' ? 'auto' : 'ask' }}</td>
                <td :class="statusTone(d)">{{ d.proposal ? d.proposal.toUpperCase() : d.status }}</td>
                <td>{{ d.verdict || '—' }}</td>
                <td :class="d.eligible ? 'ok' : 'err'">{{ d.eligible ? 'eligible' : 'blocked' }}</td>
                <td>{{ d.execution ? d.execution.outcome : '—' }}</td>
              </tr>
              <tr v-if="!decisions.length"><td colspan="7" class="muted">No decisions yet for {{ symbol }}.</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="selected" class="trail" data-field="trail">
        <h3>Decision #{{ selected.decision_id }} <span class="muted small">{{ selected.data_label === 'test' ? 'SYNTHETIC test data' : selected.data_label }} · {{ selected.provider }}</span></h3>
        <ol class="steps">
          <li>
            <b>1 · Snapshot #{{ selected.snapshot_id }}</b> (backend facts)
            <div class="small">{{ snap?.symbol }} {{ snap?.interval }} candle {{ snap?.candle?.start_utc?.slice(11, 16) }} UTC · close
              <b data-field="snap-close">{{ snap?.candle?.close }}</b> · SMA {{ snap?.indicators?.sma_short?.window }}
              {{ num(snap?.indicators?.sma_short?.value) }} / SMA {{ snap?.indicators?.sma_long?.window }}
              {{ num(snap?.indicators?.sma_long?.value) }} · short {{ snap?.indicators?.short_vs_long }} long ·
              crossover <b data-field="snap-cross">{{ snap?.indicators?.crossover_at_candle }}</b></div>
            <div class="small">Account: cash {{ money(snap?.account?.cash) }} · {{ snap?.account?.position?.shares ?? 0 }} shares · buy {{ snap?.account?.buy_quantity }} / sell {{ snap?.account?.sell_quantity }}</div>
            <figure v-if="selected.image_url" class="shot">
              <img :src="selected.image_url" :alt="`Chart sent to the model for decision ${selected.decision_id}`" data-field="trail-image" />
              <figcaption class="small muted">PNG sent to the model ({{ selected.image_width }}×{{ selected.image_height }}), cutoff = the snapshot candle</figcaption>
            </figure>
          </li>
          <li>
            <b>2 · Analyst</b> <span class="muted small">{{ selected.analyst_model || '—' }}</span>
            <div class="small" data-field="analyst">status {{ selected.status }} · proposal
              <b>{{ selected.proposal ? selected.proposal.toUpperCase() : 'none' }}</b>
              <span v-if="selected.proposal_probability != null"> (probability {{ selected.proposal_probability.toFixed(2) }})</span>
              <span v-if="selected.error" class="err"> · {{ selected.error }}</span></div>
            <div v-if="selected.chart" class="small" data-field="chart-answers">Chart: crossover <b>{{ selected.chart.crossover ?? 'missing' }}</b>
              vs Python <b>{{ selected.chart.python_crossover }}</b> · evidence <b>{{ selected.chart.evidence ?? 'missing' }}</b></div>
          </li>
          <li>
            <b>3 · Reviewer</b> <span class="muted small">{{ selected.reviewer_model || '—' }}</span>
            <div class="small" data-field="verdict">{{ selected.verdict || (selected.reviewer ? `no verdict (${selected.reviewer.status})` : 'not asked') }}</div>
          </li>
          <li>
            <b>4 · Python checks</b> <span :class="selected.eligible ? 'ok' : 'err'" data-field="eligible">{{ selected.eligible ? 'eligible' : 'not eligible' }}</span>
            <ul class="checks small">
              <li v-for="c in selected.checks" :key="c.name" :class="c.ok ? 'ok' : 'err'">{{ c.ok ? '✓' : '✗' }} {{ c.name }}: {{ c.detail }}</li>
            </ul>
          </li>
          <li>
            <b>5 · Action</b>
            <div v-if="selected.execution" class="small" data-field="execution">
              <b>{{ selected.execution.outcome }}</b> — {{ selected.execution.reason }}
              <span v-if="selected.execution.order"> · order {{ selected.execution.order.status }}</span>
              <span v-if="selected.execution.fill"> · filled {{ selected.execution.fill.quantity }} @ {{ selected.execution.fill.price }}
                → cash {{ money(selected.execution.fill.cash_after) }}, {{ selected.execution.fill.shares_after }} shares</span>
            </div>
            <div v-else class="small muted">No action taken (a chart question alone never places an order).
              <button v-if="selected.eligible && selected.proposal && !['hold', 'wait'].includes(selected.proposal)" type="button"
                class="btn sm" data-action="apply" @click="apply">Apply to paper account</button></div>
          </li>
        </ol>
        <p class="small expl" data-field="explanation">{{ selected.explanation }}</p>

      </div>
    </div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { ApiError, getJSON, postJSON, putJSON } from '../lib/api.js'
import { VoiceSession } from '../lib/voice.js'

const props = defineProps({
  symbol: String,
  timeframe: String,
  mode: String,
  latestCompleted: { type: Number, default: null }, // start_ms of the newest completed candle (from Python values)
  replay: { type: Object, default: null },
  capture: { type: Function, required: true },       // (cutoffStartMs) => { dataUrl } | null
})
const emit = defineEmits(['account', 'traded'])

const accounts = ref([])
const accountId = ref(null)
const bot = ref(null)
const cfg = reactive({ buy_quantity: 1, sell_quantity: 1 })
const decisions = ref([])
const selected = ref(null)
const busy = ref(false)
const error = ref(null)
const cycleNote = ref('')
const audioEl = ref(null)
const voice = reactive({ active: false, mic: false, status: '', lines: [] })
let session = null
let lastHandled = null
let cycleBusy = false
let pendingCandle = null

const snap = computed(() => selected.value?.snapshot || null)
const usable = computed(() => props.symbol && props.symbol !== 'SAMPLE' && props.mode !== 'sample' && props.timeframe === '1m')
const canAsk = computed(() => usable.value && accountId.value != null && props.latestCompleted != null && !busy.value)
const canAutomate = computed(() => usable.value && accountId.value != null)
const disabledReason = computed(() => {
  if (props.mode === 'sample' || props.symbol === 'SAMPLE') return 'Open a recorded or live symbol to use the bot.'
  if (props.timeframe !== '1m') return 'The bot works on 1-minute candles: switch the chart to 1m.'
  if (props.latestCompleted == null) return 'Waiting for a completed candle with indicator values.'
  return ''
})

function money(v) {
  if (v == null) return '—'
  return Number(v).toLocaleString('en-US', { style: 'currency', currency: 'USD' })
}
function num(v) { return v == null ? 'n/a' : String(+Number(v).toFixed(4)) } // display only; Python keeps full precision
function hm(ms) { return ms == null ? '—' : new Date(ms).toISOString().slice(11, 16) }
function statusTone(d) { return d.status === 'answered' ? '' : 'err' }

async function loadAccounts() {
  accounts.value = await getJSON('/api/paper/accounts')
  if (accountId.value == null && accounts.value.length) accountId.value = accounts.value[0].account_id
}
async function loadBot() {
  if (accountId.value == null) return
  bot.value = await getJSON(`/api/trade-bots/${accountId.value}`)
  cfg.buy_quantity = bot.value.buy_quantity
  cfg.sell_quantity = bot.value.sell_quantity
}
async function loadDecisions() {
  if (accountId.value == null || !props.symbol) return
  const rows = await getJSON(`/api/trade-decisions?symbol=${encodeURIComponent(props.symbol)}&account_id=${accountId.value}&limit=40`)
  decisions.value = rows
  if (selected.value) selected.value = rows.find((r) => r.decision_id === selected.value.decision_id) || selected.value
  else if (rows.length) selected.value = rows[0] // show the latest decision (and enable voice) right away
}
async function selectId(id) {
  selected.value = await getJSON(`/api/trade-decisions/${id}`)
}

function snapshotBody(candle) {
  const body = { account_id: accountId.value, symbol: props.symbol, timeframe: '1m', mode: props.mode === 'replay' ? 'replay' : 'live' }
  if (props.mode === 'replay' && props.replay) { body.cursor = props.replay.cursor; body.clock_us = props.replay.clock_us }
  if (candle != null) body.candle_start_ms = candle
  return body
}

// Freeze the snapshot first, render the chart through exactly that candle, then send both.
async function analyse(candle, purpose) {
  const s = await postJSON('/api/trade-snapshots', snapshotBody(candle))
  let image = null
  if (s.candle_start_ms != null) {
    const shot = await props.capture(s.candle_start_ms)
    image = shot?.dataUrl || null
  }
  try {
    return await postJSON('/api/trade-decisions', { snapshot_id: s.snapshot_id, purpose, image })
  } catch (err) {
    if (err instanceof ApiError && err.status === 422 && err.detail?.decision) {
      error.value = err.detail.message
      return err.detail.decision
    }
    throw err
  }
}

async function ask() {
  busy.value = true
  error.value = null
  try {
    const d = await analyse(props.latestCompleted, 'question')
    selected.value = d
    await loadDecisions()
  } catch (err) {
    error.value = `Decision request failed: ${err.message}`
  } finally {
    busy.value = false
  }
}

async function apply() {
  error.value = null
  try {
    const d = await postJSON(`/api/trade-bots/${accountId.value}/apply`, { decision_id: selected.value.decision_id })
    selected.value = d
    emit('traded')
    await loadDecisions()
  } catch (err) {
    error.value = `Apply failed: ${err.message}`
  }
}

async function setEnabled(enabled) {
  error.value = null
  try {
    bot.value = await putJSON(`/api/trade-bots/${accountId.value}`, {
      enabled, symbol: props.symbol, timeframe: '1m', buy_quantity: cfg.buy_quantity, sell_quantity: cfg.sell_quantity,
    })
    lastHandled = props.latestCompleted // act only on candles completed after Start
    cycleNote.value = enabled ? 'Waiting for the next completed candle…' : ''
  } catch (err) {
    error.value = `Could not ${enabled ? 'start' : 'stop'} automation: ${err.message}`
  }
}

// Paper automation: one snapshot + chart capture + reviewed decision per newly completed candle.
async function cycle(candle) {
  if (cycleBusy) { pendingCandle = candle; return }
  cycleBusy = true
  try {
    cycleNote.value = `Analysing the ${hm(candle)} UTC candle…`
    const d = await analyse(candle, 'automation')
    const r = d.execution_result
    cycleNote.value = `#${d.decision_id} ${hm(candle)}: ${d.proposal ? d.proposal.toUpperCase() : d.status} → ${r ? r.outcome : 'no action'}`
    selected.value = d
    emit('traded')
    await loadDecisions()
  } catch (err) {
    error.value = `Automation cycle failed (no order): ${err.message}`
  } finally {
    cycleBusy = false
    if (pendingCandle != null && pendingCandle !== candle) {
      const next = pendingCandle
      pendingCandle = null
      if (bot.value?.enabled) cycle(next)
    }
  }
}

watch(() => props.latestCompleted, (start) => {
  if (start == null || !bot.value?.enabled || bot.value.symbol !== props.symbol || props.timeframe !== '1m') return
  if (lastHandled != null && start <= lastHandled) return
  lastHandled = start
  cycle(start)
})
watch(accountId, async (id) => {
  emit('account', id)
  selected.value = null
  await loadBot()
  await loadDecisions()
})
watch(() => props.symbol, () => { selected.value = null; loadDecisions() })

// ---------------------------------------------------------------- voice
function startVoice() {
  if (!selected.value) return
  voice.active = true
  voice.lines = []
  session = new VoiceSession({
    decisionId: selected.value.decision_id,
    audio: audioEl.value,
    onState: (state, detail) => {
      voice.status = detail || state
      if (['failed', 'ended'].includes(state)) voice.active = false
    },
    onMic: (on) => { voice.mic = on },
    onTranscript: (role, text) => {
      // Input and output transcripts arrive interleaved: append to this role's line if it is one of the last two.
      const n = voice.lines.length
      const i = [n - 1, n - 2].find((k) => k >= 0 && voice.lines[k].role === role)
      if (i !== undefined) voice.lines[i].text += text
      else voice.lines.push({ role, text })
    },
  })
  session.start()
}
function endVoice() { session?.end() }

const poll = setInterval(() => { if (accountId.value != null) loadDecisions().catch(() => {}) }, 5000)
onMounted(async () => {
  try { await loadAccounts() } catch (err) { error.value = `Could not load accounts: ${err.message}` }
})
onBeforeUnmount(() => { clearInterval(poll); session?.cleanup() })
defineExpose({ accountId, loadAccounts })
</script>

<style scoped>
.bot { background: var(--surface); border-bottom: 1px solid var(--line); padding: 12px 14px 14px; }
.b-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap; }
h2 { margin: 0; font-size: 14px; }
h3 { margin: 10px 0 4px; font-size: 12.5px; color: var(--ink-2); }
.small { font-size: 12px; }
select, input { background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2); border-radius: 4px; padding: 2px 5px; font-size: 12px; }
input[type='number'] { width: 56px; }
.controls { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 0; }
.on { color: #4fd1b4; font-weight: 600; }
.ok { color: #4fd1b4; }
.err { color: #ff9c9c; }
.cols { display: grid; grid-template-columns: minmax(0, 0.9fr) minmax(0, 1.4fr); gap: 14px; }
@media (max-width: 1100px) { .cols { grid-template-columns: 1fr; } }
table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
th { text-align: left; color: var(--ink-3); font-weight: 500; padding: 3px 5px; border-bottom: 1px solid var(--line); }
td { padding: 3px 5px; border-bottom: 1px solid var(--line); cursor: pointer; }
tr.sel td { background: var(--surface-3); }
tr:focus-visible td { outline: 1px solid var(--accent); }
.steps { margin: 0; padding-left: 0; list-style: none; display: grid; gap: 7px; }
.steps > li { border-left: 2px solid var(--line-2); padding: 2px 0 2px 9px; }
.checks { margin: 3px 0 0; padding-left: 14px; }
.shot { margin: 6px 0 0; }
.shot img { max-width: 100%; max-height: 220px; border: 1px solid var(--line-2); border-radius: 4px; display: block; }
.expl { color: var(--ink-2); line-height: 1.45; margin: 8px 0; }
.voice { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 4px 0 8px; padding: 8px 10px;
  border: 1px solid var(--line-2); border-radius: 8px; background: var(--surface-2); }
.acct select { font-size: 13px; padding: 4px 8px; border-color: var(--accent); }
.mic { color: #ff7b7b; font-weight: 600; }
.audio { height: 28px; max-width: 220px; }
.transcript { flex-basis: 100%; max-height: 140px; overflow: auto; background: var(--surface-2); border-radius: 4px; padding: 6px 8px; line-height: 1.45; }
</style>
