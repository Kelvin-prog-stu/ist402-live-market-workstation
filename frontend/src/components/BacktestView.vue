<template>
  <section class="bt" aria-label="Backtest">
    <header class="bt-head">
      <div>
        <button type="button" class="link back" @click="$emit('close')">← Chart workstation</button>
        <h1>Backtest · SMA crossover</h1>
        <p class="muted small">Replays recorded observations in their original order. Each 1-minute candle is decided at its
          end using only what had arrived by then; orders fill at the next recorded price. Simulated, long-only, zero fees.</p>
      </div>
    </header>

    <form class="controls" @submit.prevent="run">
      <label class="field"><span>Symbol</span>
        <select v-model="symbol" aria-label="Backtest symbol"><option v-for="s in symbols" :key="s" :value="s">{{ s }}</option></select></label>
      <label class="field"><span>Recorded data</span>
        <select v-model="recKey" aria-label="Recorded period" @change="applyRec">
          <option v-for="r in recs" :key="r.key" :value="r.key">{{ r.label }}</option>
        </select></label>
      <label class="field"><span>From (UTC)</span><input v-model="fromText" type="datetime-local" step="60" aria-label="From (UTC)" /></label>
      <label class="field"><span>To (UTC)</span><input v-model="toText" type="datetime-local" step="60" aria-label="To (UTC)" /></label>
      <label class="field"><span>Short SMA</span><input v-model.number="short" type="number" min="1" aria-label="Backtest short SMA" /></label>
      <label class="field"><span>Long SMA</span><input v-model.number="long" type="number" min="2" aria-label="Backtest long SMA" /></label>
      <label class="field"><span>Shares per trade</span><input v-model.number="qty" type="number" min="1" aria-label="Shares per trade" /></label>
      <label class="field"><span>Starting cash</span><input v-model="cash" aria-label="Starting cash" /></label>
      <button type="submit" class="btn primary" :disabled="busy">{{ busy ? 'Running…' : 'Run backtest' }}</button>
    </form>
    <p v-if="error" class="err" role="alert">{{ error }}</p>

    <template v-if="result">
      <div class="cards">
        <div><span>Ending equity</span><b>{{ money(sm.ending_equity) }}</b><i :class="tone(sm.return_pct)">{{ pct(sm.return_pct) }}</i></div>
        <div><span>Realized P&amp;L</span><b :class="tone(sm.realized)">{{ money(sm.realized) }}</b></div>
        <div><span>Unrealized (end)</span><b :class="tone(sm.unrealized)">{{ money(sm.unrealized) }}</b><i>{{ sm.shares_held }} sh @ {{ money(sm.mark_price) }}</i></div>
        <div><span>Round trips</span><b>{{ sm.round_trips }}</b><i>{{ sm.wins }} win · {{ sm.losses }} loss</i></div>
        <div><span>Max drawdown</span><b>{{ pct(sm.max_drawdown_pct) }}</b><i>exposure {{ sm.exposure_pct }}%</i></div>
        <div><span>Buy &amp; hold</span><b :class="tone(sm.buy_and_hold_return_pct)">{{ pct(sm.buy_and_hold_return_pct) }}</b><i>same period, price only</i></div>
        <div><span>Candles decided</span><b>{{ sm.candles_decided }}</b><i>{{ sm.crossovers }} crossovers · {{ sm.warmup_gaps }} warm-up</i></div>
      </div>

      <div ref="host" class="chart" aria-label="Backtest chart: closes, SMA lines, fills and equity"></div>
      <p class="muted small legend"><span class="sw c"></span>1m close at decision time <span class="sw s"></span>SMA {{ result.params.short }}
        <span class="sw l"></span>SMA {{ result.params.long }} · ▲ buy fill · ▼ sell fill · lower pane: account equity at each candle end ·
        run #{{ result.run_id }} · {{ result.params.arrivals }} recorded arrivals</p>

      <div class="grid">
        <section>
          <h2>Trades</h2>
          <table>
            <thead><tr><th>Entry (UTC)</th><th>Exit (UTC)</th><th>Shares</th><th>Entry</th><th>Exit</th><th>P&amp;L</th></tr></thead>
            <tbody>
              <tr v-for="t in result.trades" :key="t.buy_fill"><td>{{ hms(t.entry_us / 1000) }}</td><td>{{ hms(t.exit_us / 1000) }}</td>
                <td class="num">{{ t.quantity }}</td><td class="num">{{ money(t.entry) }}</td><td class="num">{{ money(t.exit) }}</td>
                <td class="num" :class="tone(t.pnl)">{{ money(t.pnl) }}</td></tr>
              <tr v-if="!result.trades.length"><td colspan="6" class="muted">No completed round trip.</td></tr>
            </tbody>
          </table>
          <h2>Fills</h2>
          <table>
            <thead><tr><th>#</th><th>Executed (UTC)</th><th>Side</th><th>Qty</th><th>Price</th><th>Obs</th><th>Cash after</th></tr></thead>
            <tbody>
              <tr v-for="f in result.fills" :key="f.fill_id"><td>{{ f.fill_id }}</td><td>{{ hms(f.executed_at_us / 1000) }}</td><td>{{ f.side }}</td>
                <td class="num">{{ f.quantity }}</td><td class="num">{{ money(f.price) }}</td><td class="num">#{{ f.obs_id }}</td><td class="num">{{ money(f.cash_after) }}</td></tr>
            </tbody>
          </table>
        </section>
        <section>
          <h2>Crossover decisions</h2>
          <table>
            <thead><tr><th>Candle (UTC)</th><th>Decided at</th><th>Close</th><th>SMA {{ result.params.short }}</th><th>SMA {{ result.params.long }}</th><th>Signal</th><th>Action</th></tr></thead>
            <tbody>
              <tr v-for="x in decisions" :key="x.start_ms"><td>{{ hm(x.start_ms) }}</td><td>{{ hms(x.decided_at_us / 1000) }}</td>
                <td class="num">{{ num(x.close) }}</td><td class="num">{{ num(x.sma_short) }}</td><td class="num">{{ num(x.sma_long) }}</td>
                <td :class="x.signal === 'up' ? 'up' : 'down'">{{ x.signal }}</td><td class="small">{{ x.action || 'none (position rule)' }}</td></tr>
              <tr v-if="!decisions.length"><td colspan="7" class="muted">No crossover in the period.</td></tr>
            </tbody>
          </table>
          <h2>What this result establishes</h2>
          <ul class="explain small">
            <li><b>Established:</b> what this exact rule would have done on these recorded prices, with decisions using only data that
              had arrived by each candle's end (late rows cannot change an earlier decision), filled by the stated simulation rules.
              The accounting matches the paper account's engine and its tested examples.</li>
            <li><b>Uncertain:</b> {{ sm.candles_decided }} one-minute candles and {{ sm.round_trips }} round trip(s) are far too few to say the
              rule has an edge; another period, symbol or window can reverse the sign. Candles come from sampled Yahoo quotes, not every
              trade. Fills assume the next recorded quote was available in full with zero fees, spread and market impact. Windows chosen
              after looking at the data would overfit. Compare with buy &amp; hold over the same span.</li>
            <li v-if="sm.pending_at_end">{{ sm.pending_at_end }} order(s) were still pending at the end (no later price in the period).</li>
          </ul>
        </section>
      </div>
    </template>
  </section>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { createChart, createSeriesMarkers, LineSeries, ColorType } from 'lightweight-charts'
import { getJSON, postJSON } from '../lib/api.js'

defineEmits(['close'])
const props = defineProps({ initialSymbol: String, pair: { type: Object, default: () => ({ short: 5, long: 20 }) } })
const symbols = ref([])
const symbol = ref(props.initialSymbol && props.initialSymbol !== 'SAMPLE' ? props.initialSymbol : 'AAPL')
const recs = ref([])
const recKey = ref(null)
const fromText = ref('')
const toText = ref('')
const short = ref(props.pair.short)
const long = ref(props.pair.long)
const qty = ref(10)
const cash = ref('10000')
const busy = ref(false)
const error = ref(null)
const result = ref(null)
const host = ref(null)
let chart = null

const sm = computed(() => result.value?.summary || {})
const decisions = computed(() => (result.value?.signals || []).filter((x) => x.signal && x.trading))

function money(v) {
  if (v == null) return '—'
  const n = Number(v)
  return `${n < 0 ? '−' : ''}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
function num(v) { return v == null ? '—' : Number(v).toFixed(3) }
function pct(v) { return v == null ? '—' : `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(2)}%` }
function tone(v) { return v == null ? '' : Number(v) > 0 ? 'up' : Number(v) < 0 ? 'down' : '' }
function hms(ms) { return new Date(ms).toISOString().slice(11, 19) }
function hm(ms) { return new Date(ms).toISOString().slice(11, 16) }
const toLocal = (ms) => new Date(ms).toISOString().slice(0, 16)
const fromLocal = (s) => Date.parse(`${s}:00Z`)

async function loadRecs() {
  // Group recorded observations by UTC day (a backtest only needs a receipt-time range; restarts split recordings).
  const rows = await getJSON('/api/recordings')
  const days = new Map()
  for (const r of rows) {
    for (const p of r.per_symbol) {
      if (p.symbol !== symbol.value || !p.n) continue
      const first = Math.floor(p.first_receipt_us / 1000)
      const last = Math.floor(p.last_receipt_us / 1000)
      const key = new Date(first).toISOString().slice(0, 10)
      const d = days.get(key) || { key, first, last, n: 0, recs: [] }
      d.first = Math.min(d.first, first)
      d.last = Math.max(d.last, last)
      d.n += p.n
      d.recs.push(r.recording_id)
      days.set(key, d)
    }
  }
  recs.value = [...days.values()].sort((a, b) => b.first - a.first).map((d) => ({
    ...d, label: `${d.key} · ${new Date(d.first).toISOString().slice(11, 16)}–${new Date(d.last).toISOString().slice(11, 16)} UTC · ${d.n} obs · recordings ${d.recs.sort((a, b) => a - b).join(', ')}`,
  }))
  const pick = recs.value.find((d) => d.n >= 300) || recs.value[0]
  if (pick) { recKey.value = pick.key; applyRec() }
}

function applyRec() {
  const r = recs.value.find((x) => x.key === recKey.value)
  if (!r) return
  fromText.value = toLocal(r.first - (r.first % 60000) + 60000 * (Number(long.value) + 1))
  toText.value = toLocal(r.last - (r.last % 60000) + 60000)
}

async function run() {
  busy.value = true
  error.value = null
  try {
    result.value = await postJSON('/api/backtests', {
      symbol: symbol.value, from_us: fromLocal(fromText.value) * 1000, to_us: fromLocal(toText.value) * 1000,
      short: short.value, long: long.value, quantity: qty.value, starting_cash: String(cash.value),
    })
    await nextTick()
    draw()
  } catch (err) {
    error.value = `Backtest not run: ${err.message.replace(/^\d+: /, '')}`
  } finally {
    busy.value = false
  }
}

function draw() {
  chart?.remove()
  const css = (n, f) => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || f
  chart = createChart(host.value, {
    autoSize: true,
    layout: { background: { type: ColorType.Solid, color: css('--surface', '#15181d') }, textColor: css('--ink-3', '#7d8693'), attributionLogo: true },
    grid: { vertLines: { color: css('--chart-grid', '#222') }, horzLines: { color: css('--chart-grid', '#222') } },
    timeScale: { timeVisible: true, secondsVisible: false },
  })
  const sig = result.value.signals.filter((x) => x.trading)
  const t = (ms) => ms / 1000
  const close = chart.addSeries(LineSeries, { color: css('--ink-2', '#a9b1bc'), lineWidth: 1.5, priceLineVisible: false })
  close.setData(sig.map((x) => ({ time: t(x.start_ms), value: Number(x.close) })))
  for (const [key, color] of [['sma_short', css('--sma-short', '#e0a73c')], ['sma_long', css('--sma-long', '#5aa9e6')]]) {
    chart.addSeries(LineSeries, { color, lineWidth: 2, priceLineVisible: false, lastValueVisible: false })
      .setData(sig.map((x) => (x[key] == null ? { time: t(x.start_ms) } : { time: t(x.start_ms), value: Number(x[key]) })))
  }
  const starts = sig.map((x) => x.start_ms)
  const candleOf = (ms) => starts.filter((s) => s <= ms).pop() ?? starts[0]
  createSeriesMarkers(close, result.value.fills.map((f) => (f.side === 'buy'
    ? { time: t(candleOf(f.executed_at_us / 1000)), position: 'belowBar', color: css('--bull', '#12a085'), shape: 'arrowUp', text: `buy ${f.quantity} @ ${Number(f.price).toFixed(2)}` }
    : { time: t(candleOf(f.executed_at_us / 1000)), position: 'aboveBar', color: css('--bear', '#e0685a'), shape: 'arrowDown', text: `sell ${f.quantity} @ ${Number(f.price).toFixed(2)}` })))
  const eq = chart.addSeries(LineSeries, { color: css('--accent', '#8a7bf0'), lineWidth: 1.5, priceLineVisible: false }, 1)
  eq.setData(result.value.equity.map((e) => ({ time: t(e.at_ms - 60000), value: Number(e.equity) })))
  chart.panes()[1]?.setHeight(110)
  chart.timeScale().fitContent()
}

onMounted(async () => {
  try {
    symbols.value = (await getJSON('/api/instruments')).map((i) => i.symbol)
    await loadRecs()
  } catch (err) {
    error.value = err.message
  }
})
watch(symbol, () => loadRecs().catch((err) => { error.value = err.message }))
onBeforeUnmount(() => chart?.remove())
</script>

<style scoped>
.bt { position: fixed; inset: 0; z-index: 30; overflow-y: auto; background: var(--ground); padding: 14px 18px 28px; }
.back { background: none; border: 0; color: var(--accent); cursor: pointer; padding: 0; font-size: 12.5px; }
h1 { margin: 4px 0 2px; font-size: 24px; }
h2 { margin: 12px 0 4px; font-size: 13.5px; }
.small { font-size: 12px; }
.controls { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-top: 10px; padding: 10px 12px;
  background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); }
.field { display: grid; gap: 2px; font-size: 11px; color: var(--ink-3); }
.field input, .field select { background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2); border-radius: 4px; padding: 3px 6px; font-size: 12.5px; }
.field input[type='number'] { width: 70px; }
.err { color: #ff9c9c; }
.cards { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0; }
.cards > div { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius); padding: 8px 12px; min-width: 130px; }
.cards span { display: block; font-size: 11px; color: var(--ink-3); }
.cards b { font-size: 17px; font-family: var(--font-mono); }
.cards i { display: block; font-style: normal; font-size: 11px; color: var(--ink-3); }
.up { color: #4fd1b4; }
.down { color: #ff9c8f; }
.chart { height: 380px; border: 1px solid var(--line); border-radius: var(--radius); }
.legend { margin: 4px 0 0; }
.sw { display: inline-block; width: 14px; height: 3px; margin: 0 4px 2px 8px; vertical-align: middle; }
.sw.c { background: var(--ink-2); } .sw.s { background: var(--sma-short); } .sw.l { background: var(--sma-long); }
.grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr); gap: 16px; }
@media (max-width: 1100px) { .grid { grid-template-columns: 1fr; } }
table { width: 100%; border-collapse: collapse; font-size: 12px; background: var(--surface); }
th { text-align: left; color: var(--ink-3); font-weight: 500; padding: 4px 6px; border-bottom: 1px solid var(--line); }
td { padding: 4px 6px; border-bottom: 1px solid var(--line); }
.explain { line-height: 1.5; color: var(--ink-2); padding-left: 18px; }
</style>
