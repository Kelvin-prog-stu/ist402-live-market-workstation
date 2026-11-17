<template>
  <section class="decision" aria-labelledby="decision-title">
    <header class="d-head">
      <div>
        <h2 id="decision-title">Decision API</h2>
        <p class="muted">
          Sends a picture of the chart above to an OpenAI model and shows its choice of long, short or wait.
          The model sees only the image and a few facts about it. <b>This places no trade.</b>
        </p>
      </div>
      <div class="d-actions">
        <span class="cfg" :class="config?.configured === 'yes' ? 'ok' : 'off'"
          :title="`Provider ${config?.provider || '—'} · model ${config?.model || '—'}`">
          {{ config ? (config.configured === 'yes' ? `${config.model} · key configured` : 'OPENAI_API_KEY not set') : 'checking…' }}
        </span>
        <button type="button" class="btn primary" :disabled="busy || !canAsk" @click="$emit('ask')">
          <span v-if="busy" class="spinner" aria-hidden="true"></span>
          {{ busy ? 'Asking…' : 'Ask about this chart' }}
        </button>
      </div>
    </header>

    <p v-if="!canAsk && !busy" class="muted hint">{{ disabledReason }}</p>
    <p v-if="error" class="err" role="alert">{{ error }}</p>

    <div v-if="current" class="d-result" :class="`st-${current.status} ch-${current.choice || 'none'}`" aria-live="polite">
      <figure class="shot">
        <a v-if="current.image_url" :href="current.image_url" target="_blank" rel="noopener" title="Open the exact PNG sent to the model">
          <img :src="current.image_url" :alt="`Chart image sent with decision ${current.decision_id}`" />
        </a>
        <div v-else class="noimg muted">No image stored</div>
        <figcaption class="muted">What the model saw</figcaption>
      </figure>

      <div class="answer">
        <div class="label">{{ decisionLabel(current) }}</div>
        <p v-if="current.status !== 'answered' && current.error" class="err-detail">{{ current.error }}</p>
        <dl class="facts">
          <div><dt>Decision</dt><dd class="num">#{{ current.decision_id }}</dd></div>
          <div><dt>Chart</dt><dd>{{ current.symbol }} · {{ current.timeframe }} · {{ current.view_mode }}</dd></div>
          <div><dt>Captured candle</dt><dd class="num">{{ current.cutoff_start_ms != null ? fmtDateTime(current.cutoff_start_ms, tz, { seconds: false }) : '—' }}</dd></div>
          <div><dt>Asked at</dt><dd class="num">{{ fmtDateTime(current.created_at_us / 1000, tz) }}</dd></div>
          <div><dt>Model</dt><dd>{{ current.provider }} · {{ current.model }}</dd></div>
          <div><dt>Latency</dt><dd class="num">{{ current.latency_ms != null ? `${current.latency_ms} ms` : '—' }}</dd></div>
        </dl>

        <table v-if="rows.length" class="probs">
          <caption class="muted">Option probabilities (matched by value; not a probability of profit)</caption>
          <tbody>
            <tr v-for="r in rows" :key="String(r.value)" :class="{ sel: r.selected }">
              <th scope="row">{{ r.value }}</th>
              <td class="bar"><span :class="`b-${r.value}`" :style="{ width: barWidth(r.probability) }"></span></td>
              <td class="num">{{ fmtProbability(r.probability) }}{{ r.selected ? ' ← selected' : '' }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="current.confidence != null" class="muted small">
          Separate <code>confidence</code> field from the API: {{ current.confidence.toFixed(2) }} (not used as the choice probability).
        </p>

        <details class="asked">
          <summary>What the model was asked</summary>
          <p class="small"><b>A · Shared instructions</b> <code>questions[0].instructions</code></p>
          <p class="quote">{{ current.question?.instructions }}</p>
          <p class="small"><b>B · Choices</b> <code>questions[0].choices[]</code></p>
          <table class="choices">
            <tbody>
              <tr v-for="c in current.question?.choices || []" :key="String(c.value)">
                <th scope="row"><code>{{ c.value }}</code></th><td>{{ c.description }}</td>
              </tr>
            </tbody>
          </table>
          <p class="small"><b>Snapshot context</b> <code>input_json</code> (no candle prices or volumes)</p>
          <pre>{{ JSON.stringify(current.context, null, 2) }}</pre>
          <p class="small"><b>Chart limitations</b> <code>input_text</code></p>
          <p class="quote">{{ current.limitations_text }}</p>
        </details>
      </div>
    </div>

    <div v-if="history.length > 1" class="history">
      <span class="muted small">Earlier decisions for {{ history[0].symbol }} · {{ history[0].timeframe }}:</span>
      <button v-for="d in history.slice(0, 12)" :key="d.decision_id" type="button" class="btn sm"
        :class="{ on: current && d.decision_id === current.decision_id }" @click="$emit('select', d)">
        #{{ d.decision_id }} {{ shortLabel(d) }}
      </button>
    </div>

    <details class="flow">
      <summary>How a decision request flows</summary>
      <ol class="steps">
        <li><b>Vue dashboard</b><span>Button press. The chart is captured as a PNG (decision markers and crosshair hidden).
          Facts read from the screen: symbol, interval, last completed candle, forming candle.</span></li>
        <li><b>FastAPI</b> <code>POST /api/decisions</code><span>Checks the PNG is readable and a completed candle is visible.
          Adds backend facts: live feed state (stale or not) and volume status.</span></li>
        <li><b>Request</b> <code>POST /v1/decisions</code><span>One user message: task text + <code>input_image</code> + <code>input_json</code>
          context + <code>input_text</code> limitations, and one <code>choice</code> question named <code>chart_signal</code>.
          The key stays in the backend <code>.env</code>.</span></li>
        <li><b>OpenAI model</b><span>Interprets the picture against the instructions and choice descriptions.
          It does not explain its reasoning.</span></li>
        <li><b>FastAPI</b><span>Finds the answer by name, keeps the returned choice, matches its probability by value.
          Refusals, timeouts and errors get their own status, never a WAIT.</span></li>
        <li><b>SQLite</b> <code>decisions</code><span>One row per press: PNG, question, context, answer, status. Market
          observations are not touched.</span></li>
        <li><b>Vue dashboard</b><span>Shows the label and probabilities and marks the captured candle on the chart.
          No order is placed.</span></li>
      </ol>
    </details>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { CHOICE_LABELS, decisionLabel, fmtProbability, probabilityRows } from '../lib/decision.js'
import { fmtDateTime } from '../lib/format.js'

const props = defineProps({
  current: Object, history: { type: Array, default: () => [] }, busy: Boolean, error: String,
  config: Object, canAsk: Boolean, disabledReason: String, tz: String,
})
defineEmits(['ask', 'select'])

const rows = computed(() => probabilityRows(props.current))

function barWidth(p) {
  return typeof p === 'number' ? `${Math.max(0, Math.min(1, p)) * 100}%` : '0%'
}

function shortLabel(d) {
  if (d.status !== 'answered') return d.status.replace('_', ' ')
  return `${CHOICE_LABELS[d.choice] || d.choice} ${fmtProbability(d.choice_probability)}`
}
</script>

<style scoped>
.decision { background: var(--surface); border-bottom: 1px solid var(--line); padding: 12px 14px 14px; }
.d-head { display: flex; gap: 16px; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; }
h2 { margin: 0 0 2px; font-size: 14px; letter-spacing: 0.02em; }
.d-head p { margin: 0; max-width: 70ch; font-size: 12.5px; }
.d-actions { display: flex; gap: 10px; align-items: center; }
.cfg { font-family: var(--font-mono); font-size: 11px; padding: 3px 8px; border-radius: 999px; border: 1px solid var(--line-2); }
.cfg.ok { color: #4fd1b4; border-color: rgba(79, 209, 180, 0.4); }
.cfg.off { color: var(--warn); border-color: rgba(224, 167, 60, 0.5); }
.hint { margin: 8px 0 0; font-size: 12px; }
.err { margin: 8px 0 0; color: #ff9c9c; font-size: 12.5px; }
.d-result { display: grid; grid-template-columns: minmax(180px, 300px) 1fr; gap: 16px; margin-top: 12px;
  padding: 12px; border: 1px solid var(--line); border-radius: var(--radius); background: var(--surface-2); }
.d-result.st-answered.ch-long { border-left: 3px solid var(--bull); }
.d-result.st-answered.ch-short { border-left: 3px solid var(--bear); }
.d-result.st-answered.ch-wait { border-left: 3px solid var(--ink-3); }
.d-result:not(.st-answered) { border-left: 3px solid var(--warn); }
.shot { margin: 0; }
.shot img { width: 100%; border: 1px solid var(--line-2); border-radius: var(--radius-sm); display: block; }
.shot figcaption { font-size: 11px; margin-top: 4px; }
.noimg { height: 120px; display: grid; place-items: center; border: 1px dashed var(--line-2); border-radius: var(--radius-sm); }
.label { font-family: var(--font-mono); font-size: 20px; font-weight: 700; letter-spacing: 0.01em; }
.ch-long .label { color: #4fd1b4; }
.ch-short .label { color: #ff9c8f; }
.d-result:not(.st-answered) .label { color: var(--warn); font-size: 15px; }
.err-detail { margin: 4px 0 0; font-size: 12.5px; color: var(--ink-2); }
.facts { display: grid; grid-template-columns: repeat(auto-fill, minmax(170px, 1fr)); gap: 4px 14px; margin: 10px 0; }
.facts dt { font-size: 11px; color: var(--ink-3); }
.facts dd { margin: 0; font-size: 12.5px; }
.probs { border-collapse: collapse; width: 100%; max-width: 460px; font-size: 12.5px; }
.probs caption { text-align: left; font-size: 11px; padding-bottom: 4px; }
.probs th { text-align: left; font-family: var(--font-mono); font-weight: 500; width: 60px; padding: 2px 0; }
.probs .bar { width: 60%; padding: 2px 10px 2px 0; }
.probs .bar span { display: block; height: 8px; border-radius: 4px; background: var(--ink-3); min-width: 1px; }
.probs .bar .b-long { background: var(--bull); }
.probs .bar .b-short { background: var(--bear); }
.probs tr.sel th, .probs tr.sel td { color: var(--ink); font-weight: 700; }
.probs tr:not(.sel) { opacity: 0.75; }
.small { font-size: 11.5px; margin: 6px 0 2px; }
.asked { margin-top: 10px; font-size: 12.5px; }
.asked summary, .flow summary { cursor: pointer; color: var(--ink-2); }
.quote { margin: 2px 0 6px; padding: 6px 8px; background: var(--surface); border-left: 2px solid var(--accent); font-size: 12px; }
.choices { border-collapse: collapse; font-size: 12px; }
.choices th { text-align: left; padding: 2px 10px 2px 0; vertical-align: top; }
.choices td { padding: 2px 0; }
pre { margin: 2px 0 6px; padding: 6px 8px; background: var(--surface); font-size: 11px; overflow-x: auto; max-height: 200px; }
.history { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 10px; }
.history .btn.on { border-color: var(--accent); }
.flow { margin-top: 10px; font-size: 12.5px; }
.steps { list-style: none; margin: 10px 0 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 8px; counter-reset: step; }
.steps li { position: relative; padding: 8px 10px 8px 30px; border: 1px solid var(--line-2); border-radius: var(--radius-sm); background: var(--surface-2); counter-increment: step; }
.steps li::before { content: counter(step); position: absolute; left: 8px; top: 8px; width: 16px; height: 16px; border-radius: 50%; background: var(--accent-soft); color: var(--accent); font-size: 10px; display: grid; place-items: center; font-weight: 700; }
.steps li b { display: block; font-size: 12px; }
.steps li span { display: block; color: var(--ink-2); font-size: 11.5px; margin-top: 3px; }
.steps code, .asked code, .small code { font-size: 11px; color: var(--ink-2); }
@media (max-width: 700px) { .d-result { grid-template-columns: 1fr; } }
</style>
