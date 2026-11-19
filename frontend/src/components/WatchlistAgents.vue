<template>
  <section class="wl" aria-label="Watchlist agents">
    <header class="wl-head">
      <div>
        <button type="button" class="link back" @click="$emit('close')">← Chart workstation</button>
        <h1>Watchlist agents</h1>
        <p class="muted small">A Scanner Agent selects charts from frozen watchlist evidence; a Decision Agent assesses
          each selected chart with the Decision API. Read-only analysis: no orders, no positions.</p>
      </div>
      <span class="brand">BabyBot</span>
    </header>

    <div class="controls">
      <label class="field">
        <span class="field-label">Replay cutoff (UTC)</span>
        <select v-model.number="cutoff" :disabled="busy" aria-label="Replay cutoff">
          <option v-for="c in cutoffs" :key="c.cutoff_ms" :value="c.cutoff_ms">{{ hm(c.cutoff_ms) }} · {{ day(c.cutoff_ms) }}</option>
        </select>
      </label>
      <label class="field">
        <span class="field-label">Minimum close rise</span>
        <select v-model="minRise" :disabled="busy" aria-label="Minimum close rise">
          <option v-for="o in RISES" :key="o.v" :value="o.v">{{ o.label }}</option>
        </select>
      </label>
      <label class="field">
        <span class="field-label">Max candidates</span>
        <select v-model.number="maxCandidates" :disabled="busy" aria-label="Max candidates">
          <option v-for="n in [1, 2, 3]" :key="n" :value="n">{{ n }}</option>
        </select>
      </label>
      <button type="button" class="btn primary" :disabled="busy || !cutoff" @click="runOnce">Run once</button>
      <button type="button" class="btn" :disabled="busy || !cutoff" @click="start">Start</button>
      <button type="button" class="btn" :disabled="!busy || stopping" @click="stop">Stop</button>
      <details class="settings">
        <summary>Monitor settings</summary>
        <label>Interval (s) <input v-model.number="intervalS" type="number" min="0" max="600" :disabled="busy" /></label>
        <label>Max cycles <input v-model.number="maxCycles" type="number" min="1" max="20" :disabled="busy" /></label>
        <label>Session call limit <input v-model.number="callLimit" type="number" min="1" max="200" :disabled="busy" /></label>
        <p class="muted small">The limit counts every agent model request and every Decision API call.</p>
      </details>
    </div>

    <p class="status" aria-live="polite">
      <b>{{ statusText }}</b>
      <span v-if="cycleResult"> · {{ day(cycleResult.cutoff_ms) }} {{ hm(cycleResult.cutoff_ms) }} UTC · Cycle {{ cycleResult.cycle }}</span>
      <span v-if="sessionInfo"> · {{ sessionInfo.calls }} model calls · {{ sessionInfo.call_limit }} allowed</span>
      <span v-if="error" class="err"> · {{ error }}</span>
    </p>

    <div class="grid">
      <section class="card">
        <header class="card-head"><h2>Scanner watchlist</h2><span class="muted small">{{ rows.length }} tickers</span></header>
        <table class="scan">
          <thead>
            <tr><th>Ticker</th><th>Close 1</th><th>Close 2</th><th>Change</th><th>Scanner</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in rows" :key="r.capture_id" :class="{ sel: r.symbol === selected }" tabindex="0"
              @click="selected = r.symbol" @keydown.enter="selected = r.symbol">
              <td><b>{{ r.symbol }}</b><div class="muted tiny">{{ r.data_label === 'recorded' ? 'Recorded' : r.data_label }}</div></td>
              <td class="num">{{ r.status === 'ready' ? r.bars[0].close : '—' }}</td>
              <td class="num">{{ r.status === 'ready' ? r.bars[1].close : '—' }}</td>
              <td class="num" :class="changeClass(r)">{{ r.status === 'ready' ? change(r) : '—' }}</td>
              <td><span class="pill" :class="scanStatus(r).toLowerCase()">{{ scanStatus(r) }}</span></td>
            </tr>
            <tr v-if="!rows.length"><td colspan="5" class="muted small">Choose a cutoff and press Run once.</td></tr>
          </tbody>
        </table>
        <p class="muted small">The scanner compares the two closing prices before the cutoff. Select a ticker to inspect its saved chart.</p>
      </section>

      <section class="card">
        <header class="card-head"><h2>Chart assessment</h2><span class="muted small">{{ selected || '—' }}</span></header>
        <template v-if="selectedRow">
          <div class="verdict" :class="verdictClass">
            <div class="v-top">
              <b>{{ verdictText }}</b>
              <span class="muted small">Signal for {{ hm(selectedRow.cutoff_ms) }} UTC</span>
            </div>
            <div v-if="selectedRow.bars.length === 2" class="small">
              <span v-for="(b, i) in selectedRow.bars" :key="b.start_ms" class="bar-tag">
                <b>{{ i + 1 }}</b> {{ hm(b.start_ms) }} UTC · {{ Number(b.close) > Number(b.open) ? 'up' : Number(b.close) < Number(b.open) ? 'down' : 'flat' }}
              </span>
            </div>
          </div>
          <figure v-if="selectedRow.image_url" class="shot">
            <img :src="selectedRow.image_url" :alt="`Saved chart ${selectedRow.capture_id}`" />
            <figcaption class="muted small">{{ selectedRow.capture_id }} · {{ selectedRow.data_label }} · bars {{ selectedRow.bars.map((b) => hm(b.start_ms)).join(', ') }} UTC · {{ selectedRow.status_note }}</figcaption>
          </figure>
          <p v-else class="muted small">No chart capture is available ({{ selectedRow.status_note }}).</p>
          <p v-if="observation" class="small"><b>Scanner observation</b> {{ observation }}</p>
          <p v-if="assessment" class="small muted">Decision #{{ assessment.decision_id }} · candle {{ hm(Date.parse(assessment.candle_utc)) }} UTC ·
            chart time {{ assessment.chart_time_utc }} · {{ assessment.model }}<span v-if="assessment.confidence != null"> · confidence {{ assessment.confidence.toFixed(2) }} (separate field)</span></p>
        </template>
        <p v-else class="muted small">No chart selected.</p>
      </section>
    </div>

    <section class="card log">
      <header class="card-head"><h2>Activity log</h2>
        <span class="muted small" v-if="sessionInfo">{{ sessionInfo.calls }} model calls · {{ sessionInfo.call_limit }} allowed · session {{ sessionInfo.session_id }}</span></header>
      <ol>
        <li v-for="e in log" :key="e.seq" :class="`k-${e.kind}`">
          <span class="seq">{{ String(e.seq).padStart(2, '0') }}</span>
          <span class="actor">{{ e.actor }}</span>
          <span class="txt"><b v-if="e.ticker">{{ e.ticker }}</b> {{ e.text }}</span>
          <span class="cid">{{ e.capture_id || '' }}</span>
        </li>
        <li v-if="!log.length" class="muted small">No activity yet.</li>
      </ol>
    </section>

    <div ref="stage" class="stage" aria-hidden="true"></div>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ApiError, getJSON, postJSON } from '../lib/api.js'
import { ChartAdapter } from '../lib/chart.js'

defineEmits(['close'])
const RISES = [
  { v: '0', label: 'Any rise' }, { v: '0.10', label: 'More than $0.10' }, { v: '0.25', label: 'More than $0.25' },
  { v: '0.50', label: 'More than $0.50' }, { v: '1.00', label: 'More than $1.00' },
]

const cutoffs = ref([])
const cutoff = ref(null)
const minRise = ref('0')
const maxCandidates = ref(2)
const intervalS = ref(5)
const maxCycles = ref(3)
const callLimit = ref(30)
const busy = ref(false)
const stopping = ref(false)
const error = ref(null)
const rows = ref([])
const selected = ref(null)
const cycleResult = ref(null)
const sessionInfo = ref(null)
const statusText = ref('Ready')
const stage = ref(null)
let sessionId = null
let adapter = null
let wake = null

const log = computed(() => sessionInfo.value?.log || [])
const selectedRow = computed(() => rows.value.find((r) => r.symbol === selected.value) || null)
const assessment = computed(() => (selectedRow.value && cycleResult.value?.assessments?.[selectedRow.value.capture_id]) || null)
const late = computed(() => (cycleResult.value?.late || []).find((x) => x.capture_id === selectedRow.value?.capture_id))
const failure = computed(() => (cycleResult.value?.failures || []).find((x) => x.capture_id === selectedRow.value?.capture_id))
const observation = computed(() => (cycleResult.value?.candidates || []).find((c) => c.capture_id === selectedRow.value?.capture_id)?.observation)
const verdictText = computed(() => {
  if (assessment.value) return assessment.value.label
  if (late.value) return `Late result for the stopped run: ${late.value.label}`
  if (failure.value) return `No assessment: ${failure.value.error}`
  if (!cycleResult.value) return 'Not run yet.'
  if (cycleResult.value.scanner?.shortlist == null) {
    const f = cycleResult.value.failures?.[0]
    return `The scan did not complete (${cycleResult.value.state})${f ? `: ${f.error}` : ''}. No chart was assessed.`
  }
  if (!cycleResult.value.candidates.length) return 'No candidates. The Decision Agent received no chart.'
  return 'Not selected by the scanner; no assessment for this chart.'
})
const verdictClass = computed(() => (assessment.value ? `ch-${assessment.value.choice}` : 'none'))

function hm(ms) { return new Date(ms).toISOString().slice(11, 16) }
function day(ms) { return new Date(ms).toISOString().slice(0, 10) }
function change(r) {
  const d = Number(r.bars[1].close) - Number(r.bars[0].close)
  return `${d > 0 ? '+' : ''}${d.toFixed(2)}`
}
function changeClass(r) {
  if (r.status !== 'ready') return ''
  const d = Number(r.bars[1].close) - Number(r.bars[0].close)
  return d > 0 ? 'up' : d < 0 ? 'down' : ''
}
function scanStatus(r) {
  if (r.status === 'stale') return 'Stale'
  if (r.status === 'missing') return 'Missing'
  const c = cycleResult.value
  if (!c || c.cutoff_ms !== r.cutoff_ms || c.scanner?.shortlist == null) return 'Ready' // not scanned (yet)
  if (c.candidates.some((x) => x.capture_id === r.capture_id)) return 'Selected'
  if (c.rejected.some((x) => x.capture_id === r.capture_id)) return 'Rejected'
  return 'Skipped'
}

// Render each ticker's chart at the cutoff with the dashboard's own chart code, then freeze rows + images.
async function prepare(cut) {
  const ev = await getJSON(`/api/watchlist/evidence?cutoff_ms=${cut}`)
  const images = {}
  if (!adapter) adapter = new ChartAdapter(stage.value, { tz: 'UTC' })
  for (const r of ev.rows) {
    if (r.status === 'missing') continue
    adapter.setAll(r.candles)
    const shot = await adapter.capture()
    images[r.symbol] = shot.dataUrl
  }
  return postJSON('/api/watchlist/captures', { cutoff_ms: cut, images })
}

async function newSession() {
  const s = await postJSON('/api/monitor/sessions', {
    min_rise: minRise.value, max_candidates: maxCandidates.value, interval_s: intervalS.value,
    max_cycles: maxCycles.value, call_limit: callLimit.value,
  })
  sessionId = s.session_id
  sessionInfo.value = s
}

async function runCycle(cut) {
  statusText.value = `Preparing evidence for ${hm(cut)} UTC`
  const prep = await prepare(cut)
  rows.value = prep.captures
  if (!selected.value || !rows.value.some((r) => r.symbol === selected.value)) selected.value = rows.value[0]?.symbol
  statusText.value = 'Running scanner and decision agents'
  try {
    const r = await postJSON(`/api/monitor/sessions/${sessionId}/cycles`, { cutoff_ms: cut })
    cycleResult.value = r.cycle
    sessionInfo.value = r.session
    rows.value = r.captures
    const first = r.cycle.candidates[0]
    if (first) selected.value = first.ticker
    statusText.value = { completed: 'Completed', stopped: 'Stopped', limit_reached: 'Session limit reached', failed: 'Failed' }[r.cycle.state] || r.cycle.state
    return r.session.state
  } catch (err) {
    const d = err instanceof ApiError ? err.detail : null
    if (d?.session) sessionInfo.value = d.session
    throw err
  }
}

async function runOnce() {
  busy.value = true
  error.value = null
  try {
    await newSession()
    await runCycle(cutoff.value)
  } catch (err) {
    error.value = err.message
    statusText.value = 'Not completed'
  } finally {
    busy.value = false
    stopping.value = false
    await refreshSession()
  }
}

// Start: successive recorded minutes from the chosen cutoff, one cycle at a time, until Stop or a limit.
async function start() {
  busy.value = true
  error.value = null
  try {
    await newSession()
    const latest = cutoffs.value[0]?.cutoff_ms ?? cutoff.value
    for (let i = 0; i < maxCycles.value; i++) {
      const cut = cutoff.value + i * 60_000
      if (cut > latest) { statusText.value = 'No later recorded minute'; break }
      const state = await runCycle(cut)
      if (state !== 'idle' || stopping.value) break
      statusText.value = `Waiting ${intervalS.value} s before the next cycle`
      await new Promise((resolve) => { wake = resolve; setTimeout(resolve, intervalS.value * 1000) })
      if (stopping.value) break
    }
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
    stopping.value = false
    await refreshSession()
  }
}

async function stop() {
  stopping.value = true
  wake?.()
  if (!sessionId) return
  try {
    sessionInfo.value = await postJSON(`/api/monitor/sessions/${sessionId}/stop`, {})
    statusText.value = 'Stopping: no new work starts'
  } catch (err) {
    error.value = err.message
  }
}

async function refreshSession() {
  if (!sessionId) return
  try {
    const s = await getJSON(`/api/monitor/sessions/${sessionId}`)
    sessionInfo.value = s
  } catch { /* keep the last state */ }
}

onMounted(async () => {
  try {
    const r = await getJSON('/api/watchlist/cutoffs')
    cutoffs.value = r.cutoffs
    cutoff.value = r.cutoffs[Math.min(5, r.cutoffs.length - 1)]?.cutoff_ms ?? null
  } catch (err) {
    error.value = `Cutoffs unavailable: ${err.message}`
  }
})
onBeforeUnmount(() => adapter?.destroy())
</script>

<style scoped>
.wl { position: fixed; inset: 0; z-index: 30; overflow-y: auto; background: var(--ground); padding: 14px 18px 28px; }
.wl-head { display: flex; justify-content: space-between; align-items: flex-start; }
.back { background: none; border: 0; color: var(--accent); cursor: pointer; padding: 0; font-size: 12.5px; }
h1 { margin: 4px 0 2px; font-size: 24px; letter-spacing: -0.01em; }
.brand { color: var(--accent); font-weight: 700; }
.small { font-size: 12px; }
.tiny { font-size: 10.5px; }
.controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-top: 12px; padding: 10px 12px;
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
.field { display: grid; gap: 2px; font-size: 11px; color: var(--ink-3); }
.field select { background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2); border-radius: var(--radius-sm); padding: 4px 6px; }
.settings { margin-left: auto; font-size: 12px; }
.settings summary { cursor: pointer; color: var(--ink-2); }
.settings label { display: block; margin-top: 4px; }
.settings input { width: 70px; margin-left: 6px; background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2); border-radius: 4px; }
.status { margin: 10px 2px; font-size: 12.5px; }
.err { color: #ff9c9c; }
.grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.15fr); gap: 12px; }
@media (max-width: 1000px) { .grid { grid-template-columns: 1fr; } }
.card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 10px 12px; }
.card-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 6px; }
h2 { margin: 0; font-size: 14px; }
.scan { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.scan th { text-align: left; color: var(--ink-3); font-weight: 500; font-size: 11px; padding: 4px 6px; border-bottom: 1px solid var(--line); }
.scan td { padding: 6px; border-bottom: 1px solid var(--line); }
.scan tr { cursor: pointer; }
.scan tr.sel td { background: var(--accent-soft); }
.scan tr:focus-visible { outline: 2px solid var(--accent); }
.up { color: #4fd1b4; }
.down { color: #ff9c8f; }
.pill { font-size: 11px; padding: 1px 7px; border-radius: 999px; background: var(--surface-3); color: var(--ink-2); }
.pill.selected { background: var(--bull-soft); color: #4fd1b4; }
.pill.stale, .pill.missing { background: var(--warn-soft); color: var(--warn); }
.pill.rejected { background: var(--danger-soft); color: #ff9c9c; }
.verdict { border: 1px solid var(--line-2); border-left: 3px solid var(--ink-3); border-radius: var(--radius-sm); padding: 6px 8px; margin-bottom: 8px; }
.verdict.ch-long { border-left-color: var(--bull); }
.verdict.ch-short { border-left-color: var(--bear); }
.v-top { display: flex; justify-content: space-between; gap: 8px; font-family: var(--font-mono); }
.bar-tag { margin-right: 12px; }
.shot { margin: 0; }
.shot img { width: 100%; border: 1px solid var(--line-2); border-radius: var(--radius-sm); display: block; }
.log { margin-top: 12px; }
.log ol { list-style: none; margin: 0; padding: 0; font-size: 12px; }
.log li { display: grid; grid-template-columns: 28px 100px 1fr auto; gap: 8px; padding: 4px 0; border-bottom: 1px solid var(--line); }
.log .seq { color: var(--ink-3); font-family: var(--font-mono); }
.log .actor { font-weight: 600; }
.log .cid { font-family: var(--font-mono); font-size: 11px; color: var(--ink-3); }
.log li.k-error .txt, .log li.k-rejected .txt { color: #ff9c9c; }
.log li.k-late .txt, .log li.k-stale .txt, .log li.k-missing .txt, .log li.k-duplicate .txt, .log li.k-limit .txt { color: var(--warn); }
.stage { position: fixed; left: -10000px; top: 0; width: 957px; height: 585px; }
</style>
