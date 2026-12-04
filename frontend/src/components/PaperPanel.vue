<template>
  <section class="paper" aria-labelledby="paper-title">
    <header class="p-head">
      <div>
        <h2 id="paper-title">Paper account <span class="muted small">simulated, long-only, zero fees</span></h2>
      </div>
      <label class="small">Account
        <select v-model.number="accountId" aria-label="Paper account">
          <option v-for="a in accounts" :key="a.account_id" :value="a.account_id">{{ a.name }} ({{ a.kind }})</option>
        </select>
      </label>
    </header>

    <div v-if="view" class="summary">
      <div><span class="k">Cash</span><b class="num" data-field="cash">{{ money(view.account.cash) }}</b></div>
      <div><span class="k">Starting cash</span><span class="num">{{ money(view.account.starting_cash) }}</span></div>
      <div v-for="p in openPositions" :key="p.symbol">
        <span class="k">{{ p.symbol }}</span>
        <b class="num" :data-field="`shares-${p.symbol}`">{{ p.shares }} sh</b> <span class="muted small">avg {{ money(p.avg_cost) }}</span>
      </div>
      <div><span class="k">Realized P&amp;L</span><b class="num" :class="tone(realized)">{{ money(realized) }}</b></div>
      <div><span class="k">Unrealized P&amp;L</span><b class="num" :class="tone(unrealized)">{{ unrealized == null ? 'unavailable' : money(unrealized) }}</b></div>
      <div><span class="k">Total P&amp;L</span><b class="num" :class="tone(total)">{{ total == null ? 'unavailable' : money(total) }}</b></div>
      <div v-if="valuationNote" class="small muted wide">{{ valuationNote }}</div>
    </div>

    <form class="order" @submit.prevent>
      <span class="small"><b>{{ symbol || '—' }}</b></span>
      <label class="small">Shares <input v-model.number="qty" type="number" min="1" step="1" aria-label="Order quantity" /></label>
      <button type="button" class="btn sm buy" :disabled="!ready" @click="send('buy')">Buy</button>
      <button type="button" class="btn sm" :disabled="!ready" @click="send('sell')">Sell</button>
      <button type="button" class="btn sm" :disabled="!ready" @click="send('close')">Close position</button>
      <button type="button" class="btn ghost sm" :disabled="!ready" @click="send('hold')">Hold</button>
      <button type="button" class="btn ghost sm" :disabled="!ready" @click="send('wait')">Wait</button>
      <span v-if="message" class="small" :class="messageTone" data-field="order-message">{{ message }}</span>
    </form>

    <div class="strategy small">
      <label><input type="checkbox" :checked="strategy?.enabled" :disabled="!ready" @change="toggleStrategy($event.target.checked)" />
        Auto-trade the SMA {{ pair.short }}/{{ pair.long }} crossover on {{ symbol }} (1m)</label>
      <span class="muted">— on a confirmed upward cross while flat: buy {{ qty }} shares; on a downward cross: close the
        position. Orders fill at the next observed price.</span>
      <span v-if="strategy?.enabled" class="on">ON since {{ hm(strategy.enabled_at_ms) }} UTC</span>
    </div>

    <details class="tables" open>
      <summary>Orders, fills and P&amp;L history</summary>
      <div class="cols">
        <div>
          <h3>Orders</h3>
          <table>
            <thead><tr><th>#</th><th>Time (UTC)</th><th>Side</th><th>Qty</th><th>Status</th><th>Source / reason</th></tr></thead>
            <tbody>
              <tr v-for="o in view?.orders || []" :key="o.order_id" :class="o.status">
                <td class="num">{{ o.order_id }}</td><td class="num">{{ hms(o.submitted_at_us / 1000) }}</td>
                <td>{{ o.close_all ? 'close' : o.side }} {{ o.symbol }}</td><td class="num">{{ o.quantity ?? 'all' }}</td>
                <td>{{ o.status }}</td><td class="small">{{ o.reject_reason || o.note || o.source }}</td>
              </tr>
              <tr v-if="!view?.orders.length"><td colspan="6" class="muted small">No orders yet.</td></tr>
            </tbody>
          </table>
        </div>
        <div>
          <h3>Fills</h3>
          <table>
            <thead><tr><th>#</th><th>Order</th><th>Executed (UTC)</th><th>Side</th><th>Qty</th><th>Price</th><th>Obs</th><th>Cash after</th><th>Shares</th></tr></thead>
            <tbody>
              <tr v-for="f in view?.fills || []" :key="f.fill_id">
                <td class="num">{{ f.fill_id }}</td><td class="num">{{ f.order_id }}</td><td class="num">{{ hms(f.executed_at_us / 1000) }}</td>
                <td>{{ f.side }}</td><td class="num">{{ f.quantity }}</td><td class="num">{{ money(f.price) }}</td>
                <td class="num">#{{ f.obs_id }}</td><td class="num">{{ money(f.cash_after) }}</td><td class="num">{{ f.shares_after }}</td>
              </tr>
              <tr v-if="!view?.fills.length"><td colspan="9" class="muted small">No fills yet.</td></tr>
            </tbody>
          </table>
        </div>
      </div>
      <h3>P&amp;L history <span class="muted small">(weighted average cost; newest first)</span></h3>
      <table class="pnl">
        <thead><tr><th>Time (UTC)</th><th>Event</th><th>Price used</th><th>Cash</th><th>Shares</th><th>Avg cost</th><th>Realized</th><th>Unrealized</th><th>Total P&amp;L</th></tr></thead>
        <tbody>
          <tr v-for="r in view?.pnl || []" :key="r.row_id" :data-row="r.row_id">
            <td class="num">{{ hms(r.at_us / 1000) }}</td><td>{{ r.description }}</td>
            <td class="small">{{ r.price == null ? 'unavailable' : money(r.price) }} <span class="muted">· {{ r.price_source }}</span></td>
            <td class="num">{{ money(r.cash) }}</td><td class="num">{{ r.shares }}</td><td class="num">{{ money(r.avg_cost) }}</td>
            <td class="num" :class="tone(r.realized)">{{ money(r.realized) }}</td>
            <td class="num" :class="tone(r.unrealized)">{{ r.unrealized == null ? 'unavailable' : money(r.unrealized) }}</td>
            <td class="num" :class="tone(r.total)">{{ r.total == null ? 'unavailable' : money(r.total) }}</td>
          </tr>
          <tr v-if="!view?.pnl.length"><td colspan="9" class="muted small">No rows yet: a row is added after each fill and each completed candle while a position is open.</td></tr>
        </tbody>
      </table>
    </details>

    <details class="assumptions small">
      <summary>How the simulation works</summary>
      <ul>
        <li>Market orders, whole shares, long only, zero fees, no spread or slippage, no partial fills.</li>
        <li>An accepted order stays <b>pending</b> until the next eligible observed price for its symbol arrives after
          submission (valid, not an exact repeat); it fills completely at that price. Execution time = that observation's receipt time.</li>
        <li>Cash (buy) and shares (sell) are checked at submission and again at the fill; a failed check rejects the order with a reason.</li>
        <li>Each button press sends a unique request ID; retrying the same request returns the same order. Hold and Wait create no order.</li>
        <li>P&amp;L: weighted average purchase cost. A sale realizes shares × (fill price − average cost); remaining shares keep the
          average. Unrealized = open shares × (valuation price − average cost). Positions are valued at the latest observed price
          on screen, and in the history at each completed 1-minute close.</li>
        <li>Fills, cash, shares and the fill's P&amp;L row are written in one SQLite transaction.</li>
      </ul>
    </details>
  </section>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { getJSON, postJSON } from '../lib/api.js'

const props = defineProps({ symbol: String, pair: { type: Object, default: () => ({ short: 5, long: 20 }) } })
const accounts = ref([])
const accountId = ref(null)
const view = ref(null)
const qty = ref(10)
const message = ref(null)
const messageTone = ref('')
let timer = null
let seq = 0
let watchOrder = null // the last order placed from this panel: its message follows the order's status

const ready = computed(() => accountId.value != null && !!props.symbol && props.symbol !== 'SAMPLE')
const strategy = computed(() => (view.value?.account.strategy_json ? JSON.parse(view.value.account.strategy_json) : null))
const openPositions = computed(() => (view.value?.positions || []).filter((p) => p.shares > 0))
const sum = (key) => (view.value?.positions || []).reduce((a, p) => (a == null || p[key] == null ? null : a + Number(p[key])), 0)
const realized = computed(() => sum('realized'))
const unrealized = computed(() => sum('unrealized'))
const total = computed(() => (realized.value == null || unrealized.value == null ? null : realized.value + unrealized.value))
const valuationNote = computed(() => {
  const v = openPositions.value.map((p) => (p.valuation ? `${p.symbol} valued at ${money(p.valuation.price)} (${p.valuation.source})` : `${p.symbol}: no usable price, valuation unavailable`))
  return v.join(' · ')
})

function money(v) {
  if (v == null) return '—'
  const n = Number(v)
  return `${n < 0 ? '−' : ''}$${Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
function tone(v) { return v == null ? '' : Number(v) > 0 ? 'up' : Number(v) < 0 ? 'down' : '' }
function hms(ms) { return new Date(ms).toISOString().slice(11, 19) }
function hm(ms) { return new Date(ms).toISOString().slice(11, 16) }
function requestId() {
  return `ui-${Date.now().toString(36)}-${(++seq).toString(36)}-${Math.random().toString(36).slice(2, 8)}`
}

async function loadAccounts() {
  accounts.value = await getJSON('/api/paper/accounts')
  if (accountId.value == null && accounts.value.length) accountId.value = accounts.value[0].account_id
}

async function refresh() {
  if (accountId.value == null) return
  try {
    view.value = await getJSON(`/api/paper/accounts/${accountId.value}`)
    const o = watchOrder && view.value.orders.find((x) => x.order_id === watchOrder)
    if (o && o.status !== 'pending') {
      const f = view.value.fills.find((x) => x.order_id === o.order_id)
      message.value = o.status === 'filled'
        ? `Order ${o.order_id} filled: ${f.side} ${f.quantity} at ${money(f.price)} (observation #${f.obs_id})`
        : `Order ${o.order_id} rejected at fill: ${o.reject_reason}`
      messageTone.value = o.status === 'filled' ? 'ok' : 'err'
      watchOrder = null
    }
  } catch (err) {
    message.value = err.message
  }
}

async function send(action) {
  message.value = null
  try {
    const r = await postJSON(`/api/paper/accounts/${accountId.value}/orders`, {
      request_id: requestId(), symbol: props.symbol, action, quantity: action === 'buy' || action === 'sell' ? qty.value : null,
    })
    if (!r.order) {
      message.value = r.note
      messageTone.value = 'muted'
    } else if (r.order.status === 'rejected') {
      message.value = `Order ${r.order.order_id} rejected: ${r.order.reject_reason}`
      messageTone.value = 'err'
    } else {
      message.value = `Order ${r.order.order_id} ${r.order.status}: fills at the next observed ${props.symbol} price`
      messageTone.value = 'ok'
      watchOrder = r.order.order_id
    }
  } catch (err) {
    message.value = err.message
    messageTone.value = 'err'
  }
  await refresh()
}

async function toggleStrategy(enabled) {
  try {
    const res = await fetch(`/api/paper/accounts/${accountId.value}/strategy`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled, symbol: props.symbol, short: props.pair.short, long: props.pair.long, quantity: qty.value }),
    })
    if (!res.ok) throw new Error((await res.json()).detail)
  } catch (err) {
    message.value = `Strategy not changed: ${err.message}`
    messageTone.value = 'err'
  }
  await refresh()
}

watch(accountId, refresh)
onMounted(async () => {
  try {
    await loadAccounts()
    await refresh()
  } catch (err) {
    message.value = `Paper account unavailable: ${err.message}`
  }
  timer = setInterval(refresh, 2000)
})
onBeforeUnmount(() => clearInterval(timer))
async function selectAccount(id) { // Part 4.3: follow the AI bot's account so its fills show here
  if (id == null) return
  if (!accounts.value.some((a) => a.account_id === id)) await loadAccounts()
  accountId.value = id
}

defineExpose({ refresh, loadAccounts, selectAccount })
</script>

<style scoped>
.paper { background: var(--surface); border-bottom: 1px solid var(--line); padding: 12px 14px 14px; }
.p-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; flex-wrap: wrap; }
h2 { margin: 0; font-size: 14px; }
h3 { margin: 10px 0 4px; font-size: 12.5px; color: var(--ink-2); }
.small { font-size: 12px; }
select, input { background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2); border-radius: 4px; padding: 2px 5px; font-size: 12px; }
input[type='number'] { width: 64px; }
.summary { display: flex; flex-wrap: wrap; gap: 6px 22px; margin: 8px 0; align-items: baseline; }
.summary .k { display: block; font-size: 11px; color: var(--ink-3); }
.summary b { font-size: 15px; }
.summary .wide { flex-basis: 100%; }
.up { color: #4fd1b4; }
.down { color: #ff9c8f; }
.order { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 0; border-top: 1px solid var(--line); }
.btn.buy { border-color: var(--bull); }
.ok { color: #4fd1b4; }
.err { color: #ff9c9c; }
.strategy { padding: 4px 0 6px; }
.strategy .on { margin-left: 8px; color: #4fd1b4; font-weight: 600; }
.tables summary, .assumptions summary { cursor: pointer; color: var(--ink-2); font-size: 12.5px; }
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.3fr); gap: 12px; }
@media (max-width: 1100px) { .cols { grid-template-columns: 1fr; } }
table { width: 100%; border-collapse: collapse; font-size: 11.5px; }
th { text-align: left; color: var(--ink-3); font-weight: 500; padding: 3px 5px; border-bottom: 1px solid var(--line); }
td { padding: 3px 5px; border-bottom: 1px solid var(--line); }
tr.rejected td { color: #ff9c9c; }
tr.pending td { color: var(--warn); }
.pnl { margin-top: 2px; }
.assumptions ul { margin: 6px 0 0; padding-left: 18px; color: var(--ink-2); line-height: 1.5; }
</style>
