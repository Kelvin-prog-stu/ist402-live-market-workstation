<template>
  <div class="app" :class="{ 'is-replay': mode === 'replay' }" @keydown="onKey">
    <a class="skip-link" href="#chart">Skip to chart</a>

    <MarketHeader
      :instruments="instruments"
      :symbol="symbol"
      :timeframe="timeframe"
      :policy="policy"
      :instrument="instrument"
      :mode="mode"
      :tz="tz"
      :last="headerLast"
      :ages="ages"
      :feed="feed"
      :link="linkView"
      :replay="replay"
      :session="sessionInfo"
      @update:symbol="changeSymbol"
      @update:timeframe="changeTimeframe"
      @update:policy="changePolicy"
    />

    <Watchlist :instruments="instruments" :feed="feed" :symbol="symbol" :mode="mode" :now="serverNow"
      @select="changeSymbol" />

    <nav class="section-nav" aria-label="Sections">
      <span class="nav-label">Go to</span>
      <button v-for="s in sections" :key="s.id" type="button" class="tab" :class="{ active: activeSection === s.id }"
        :data-nav="s.id" @click="goTo(s.id)">{{ s.label }}</button>
      <span class="spacer"></span>
      <button type="button" class="btn sm" @click="backtestOpen = true">Backtest →</button>
      <button type="button" class="btn sm" @click="watchlistOpen = true">Watchlist agents →</button>
      <button type="button" class="btn sm" :class="{ primary: !chat.open }" @click="chat.open = !chat.open">
        {{ chat.open ? 'Hide chat' : 'Chat assistant' }}</button>
    </nav>

    <div class="workspace" :class="{ 'has-drawer': selectedStart != null, 'has-chat': chat.open }">
      <main class="chart-col" aria-label="Chart">
        <div id="sec-chart" class="section-anchor"></div>
        <IndicatorBar ref="indicatorBar" :pair="pair" @changed="onIndicatorsChanged" />
        <ChartPanel
          id="chart"
          ref="chartPanel"
          :tz="tz"
          :mode="mode"
          :loading="loading"
          :empty="!loading && !candleCount"
          :empty-text="emptyText"
          :at-latest="atLatest"
          :latest="latest"
          :hover="hover"
          :timeframe="timeframe"
          :decimals="decimals"
          :indicators="indicatorValues"
          @hover="hover = $event"
          @select="onSelect"
          @at-latest="atLatest = $event"
          @move="moveSelection"
        />
        <SelectedTable
          :candle="selectedCandle || latest"
          :pinned="selectedCandle != null"
          :tz="tz"
          :decimals="decimals"
          :timeframe="timeframe"
        />
        <div id="sec-bot" class="section-anchor"></div>
        <TradingBotPanel
          :symbol="symbol"
          :timeframe="timeframe"
          :mode="mode"
          :latest-completed="latestCompleted"
          :replay="replay"
          :capture="captureAt"
          @account="botAccountId = $event; paperPanel?.selectAccount($event)"
          @traded="paperPanel?.refresh()"
        />
        <div id="sec-paper" class="section-anchor"></div>
        <PaperPanel ref="paperPanel" :symbol="symbol" :pair="pair" />
        <div id="sec-ask" class="section-anchor"></div>
        <DecisionPanel
          :current="decision.current"
          :history="decision.list"
          :busy="decision.busy"
          :error="decision.error"
          :config="decision.config"
          :can-ask="canAskDecision"
          :disabled-reason="askDisabledReason"
          :tz="tz"
          @ask="askDecision"
          @select="decision.current = $event"
        />
      </main>

      <CandleInspector
        v-if="selectedStart != null"
        :data="inspect.data"
        :loading="inspect.loading"
        :error="inspect.error"
        :mode="mode"
        :tz="tz"
        :decimals="decimals"
        :timeframe="timeframe"
        :replay="replay"
        @close="closeInspector"
        @show-obs="evidenceObs = $event"
        @replay-interval="replayInterval"
        @drill="drillToMinute"
      />

      <ChatPanel
        v-if="chat.open"
        :messages="chat.messages"
        :busy="chat.busy"
        :config="chat.config"
        @send="sendChat"
        @new-chat="newChat"
        @close="chat.open = false"
      />
    </div>

    <div id="sec-replay" class="section-anchor"></div>
    <ReplayBar
      :mode="mode"
      :symbol="symbol"
      :replay="replay"
      :empty="replayEmpty"
      :tz="tz"
      :events="replayEvents"
      @start="startReplay"
      @control="replayControl"
      @live="returnToLive"
    />

    <BottomPanels
      :symbol="symbol"
      :events="events"
      :observations="recentObs"
      :feed="feed"
      :link="linkView"
      :mode="mode"
      :tz="tz"
      :cursor="view.cursor"
      :decimals="decimals"
      @show-obs="evidenceObs = $event"
    />

    <footer class="footer">
      <span>
        Source: Yahoo Finance stream via yfinance (candles aggregated locally from sampled price updates, not exchange
        tick data). Provider delay: not reported by the stream.
      </span>
      <span>
        Charts:
        <a href="https://www.tradingview.com/" target="_blank" rel="noopener">TradingView</a>
        <a href="https://tradingview.github.io/lightweight-charts/docs" target="_blank" rel="noopener">Lightweight Charts™</a>
        5.2.1, Apache-2.0 · Copyright © TradingView, Inc.
      </span>
    </footer>

    <WatchlistAgents v-if="watchlistOpen" @close="watchlistOpen = false" />
    <BacktestView v-if="backtestOpen" :initial-symbol="symbol" :pair="pair" @close="backtestOpen = false" />
    <EvidenceDialog v-if="evidenceObs != null" :obs-id="evidenceObs" :tz="tz" @close="evidenceObs = null" />
    <div v-if="notice" class="toast" role="alert">
      {{ notice }} <button class="btn ghost sm" @click="notice = null">Dismiss</button>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef } from 'vue'
import BottomPanels from './components/BottomPanels.vue'
import CandleInspector from './components/CandleInspector.vue'
import BacktestView from './components/BacktestView.vue'
import ChatPanel from './components/ChatPanel.vue'
import IndicatorBar from './components/IndicatorBar.vue'
import PaperPanel from './components/PaperPanel.vue'
import TradingBotPanel from './components/TradingBotPanel.vue'
import WatchlistAgents from './components/WatchlistAgents.vue'
import DecisionPanel from './components/DecisionPanel.vue'
import ChartPanel from './components/ChartPanel.vue'
import EvidenceDialog from './components/EvidenceDialog.vue'
import MarketHeader from './components/MarketHeader.vue'
import ReplayBar from './components/ReplayBar.vue'
import SelectedTable from './components/SelectedTable.vue'
import Watchlist from './components/Watchlist.vue'
import { ApiError, getJSON, postJSON } from './lib/api.js'
import { ET } from './lib/format.js'
import { applyCandles, applySnapshot, createView, isCurrent, nextSub, sortedCandles, updateOffset } from './lib/protocol.js'
import { createRefresher } from './lib/refresher.js'
import { LiveSocket, socketUrl } from './lib/socket.js'

const TF_MS = { '1m': 60_000, '5m': 300_000, '15m': 900_000, '1h': 3_600_000, '1d': 86_400_000 }

const instruments = ref([])
const symbol = ref(null)
const timeframe = ref('1m')
const policy = ref(null)
const mode = ref('live')
const view = reactive(createView())
const candleCount = ref(0)
const latest = shallowRef(null)
const hover = shallowRef(null)
const selectedStart = ref(null)
const selectedCandle = shallowRef(null)
const feed = shallowRef(null)
const sessions = shallowRef({})
const lastObs = shallowRef(null)
const link = reactive({ state: 'connecting', attempt: 0, nextRetryAt: null, lastMessageAt: null })
const offsetMs = ref(0)
const now = ref(Date.now())
const replay = shallowRef(null)
const replayEvents = ref([])
const replayEmpty = shallowRef(null)
const replayRange = shallowRef(null)
const events = ref([])
const recentObs = ref([])
const loading = ref(true)
const notice = ref(null)
const atLatest = ref(true)
const evidenceObs = ref(null)
const chartPanel = ref(null)
const inspect = reactive({ data: null, loading: false, error: null })
const decision = reactive({ current: null, list: [], busy: false, error: null, config: null })

let socket = null
let inspectAbort = null
const inspectRefresh = createRefresher(() => fetchInspector(), 700)
let clockTimer = null
let lastContext = null
let pendingSeek = null

const instrument = computed(() => instruments.value.find((i) => i.symbol === symbol.value) || null)
const tz = computed(() => (instrument.value?.display_tz === 'UTC' ? 'UTC' : ET))
const decimals = computed(() => (instrument.value?.asset_class === 'crypto' ? 2 : 2))
const sessionInfo = computed(() => sessions.value?.[symbol.value] || instrument.value?.session || null)
const serverNow = computed(() => now.value + offsetMs.value)

const contextKey = () => `${view.mode}|${view.symbol}|${view.timeframe}|${view.policy}`

const emptyText = computed(() => {
  if (mode.value === 'replay') return 'No candles at this point of the replay yet. Press play or step.'
  const s = sessionInfo.value
  if (policy.value === 'regular' && s && !s.in_regular_session) {
    return 'No regular-session candles recorded yet. The NYSE regular session is closed; switch the session to "All" to see overnight or extended-hours updates.'
  }
  return 'Waiting for the first recorded observation for this symbol.'
})

const headerLast = computed(() => {
  if (mode.value === 'replay') {
    const a = replay.value?.last_arrival
    return a ? { price: a.price, source_ms: a.source_time_ms, receipt_us: a.receipt_time_us, obs_id: a.obs_id, market_hours: a.market_hours } : null
  }
  const o = lastObs.value
  return o ? { price: o.price, source_ms: o.source_time_ms, receipt_us: o.receipt_time_us, obs_id: o.obs_id, market_hours: o.market_hours } : null
})

const ages = computed(() => {
  if (mode.value === 'replay' && replay.value) {
    const f = replay.value.feed || {}
    return { source: f.source_age_ms, receipt: f.receipt_age_ms, state: f.state, induced: f.induced, clock: replay.value.clock_us / 1000 }
  }
  const sf = feed.value?.symbols?.[symbol.value]
  const last = headerLast.value
  const t = serverNow.value
  // The feed status only knows this process's arrivals; the last stored observation covers restarts.
  const srcMs = Math.max(sf?.last_source_ms || 0, last?.source_ms || 0) || null
  const rcptMs = Math.max((sf?.last_receipt_us || 0) / 1000, (last?.receipt_us || 0) / 1000) || null
  return {
    source: srcMs ? t - srcMs : null,
    receipt: rcptMs ? t - rcptMs : null,
    state: sf?.state || feed.value?.upstream?.state || 'connecting',
    induced: feed.value?.upstream?.induced_outage,
    clock: t,
  }
})

const linkView = computed(() => ({
  state: link.state,
  attempt: link.attempt,
  heartbeatAge: link.lastMessageAt ? now.value - link.lastMessageAt : null,
  nextRetryIn: link.nextRetryAt ? Math.max(0, link.nextRetryAt - now.value) : null,
}))

// ------------------------------------------------------------ subscriptions
async function loadSample() {
  // Course prompts 3-4: the synthetic CSV served by GET /api/history (practice data, no socket updates).
  mode.value = 'sample'
  replay.value = null
  replayEmpty.value = null
  const sub = nextSub(view, { mode: 'sample', symbol: 'SAMPLE', timeframe: timeframe.value, policy: 'regular' })
  loading.value = true
  try {
    const rows = await getJSON(`/api/history?source=csv&timeframe=${timeframe.value}&include_meta=true`)
    if (view.sub !== sub) return
    onMessage({ type: 'snapshot', sub, cursor: 0, candles: rows, last_obs: null })
  } catch (err) {
    notice.value = `CSV sample could not be loaded: ${err.message}`
    loading.value = false
  }
}

function subscribeLive() {
  if (!symbol.value) return
  if (symbol.value === 'SAMPLE') {
    loadSample()
    return
  }
  mode.value = 'live'
  replay.value = null
  replayEmpty.value = null
  replayEvents.value = []
  const sub = nextSub(view, { mode: 'live', symbol: symbol.value, timeframe: timeframe.value, policy: policy.value })
  loading.value = true
  socket?.send({ op: 'subscribe', sub, symbol: symbol.value, timeframe: timeframe.value, policy: policy.value })
}

function startReplay({ from_us, to_us, speed = 1, autoplay = true, seek_us = null }) {
  mode.value = 'replay'
  replayEmpty.value = null
  replayRange.value = { from_us, to_us, speed }
  const sub = nextSub(view, { mode: 'replay', symbol: symbol.value, timeframe: timeframe.value, policy: policy.value })
  loading.value = true
  pendingSeek = seek_us
  socket?.send({ op: 'replay.start', sub, symbol: symbol.value, timeframe: timeframe.value, policy: policy.value, from_us, to_us, speed, autoplay })
}

function replayControl(action, extra = {}) {
  if (mode.value !== 'replay') return
  socket?.send({ op: 'replay.control', sub: view.sub, action, ...extra })
}

function returnToLive() {
  // The pinned candle stays selected; the live snapshot re-fetches its inspector data.
  if (mode.value === 'replay') socket?.send({ op: 'replay.stop', sub: view.sub })
  subscribeLive()
}

function resubscribe() {
  if (mode.value === 'replay' && replayRange.value) {
    startReplay({ ...replayRange.value, autoplay: false, seek_us: replay.value?.clock_us ?? null })
  } else {
    subscribeLive()
  }
}

// ----------------------------------------------------------------- messages
function refreshLatest() {
  const all = sortedCandles(view)
  candleCount.value = all.length
  latest.value = all.length ? all[all.length - 1] : null
  if (selectedStart.value != null) selectedCandle.value = view.candles.get(selectedStart.value) || null
}

function covers(start, target) {
  return target >= start && target < start + (TF_MS[view.timeframe] || 60_000)
}

function onMessage(msg) {
  switch (msg.type) {
    case 'hello':
      break
    case 'status':
      feed.value = msg.feed
      sessions.value = msg.sessions || {}
      offsetMs.value = updateOffset(offsetMs.value === 0 ? null : offsetMs.value, msg.server_time_us, Date.now())
      break
    case 'snapshot': {
      if (!applySnapshot(view, msg)) return
      const same = lastContext === contextKey()
      lastContext = contextKey()
      chartPanel.value?.setAll(sortedCandles(view), { keepRange: same })
      refreshLatest()
      if (!same) loadDecisions()
      indicatorKey = latest.value?.meta.start_ms ?? null
      indicatorRefresh.request(0)
      lastObs.value = msg.last_obs
      if (msg.feed) feed.value = msg.feed
      if (msg.replay) replay.value = msg.replay
      if (msg.session) sessions.value = { ...sessions.value, [msg.symbol]: msg.session }
      loading.value = false
      if (pendingSeek != null) {
        replayControl('seek', { to_us: pendingSeek })
        pendingSeek = null
      }
      if (selectedStart.value != null) {
        chartPanel.value?.select(selectedStart.value)
        scheduleInspector(0)
      }
      break
    }
    case 'candles': {
      const r = applyCandles(view, msg)
      if (!r) return
      chartPanel.value?.applyChanged(r.changed.map((s) => view.candles.get(s)), r.removed, sortedCandles(view))
      refreshLatest()
      if ((latest.value?.meta.start_ms ?? null) !== indicatorKey) { // a new candle began: the previous one completed
        indicatorKey = latest.value?.meta.start_ms ?? null
        indicatorRefresh.request()
      }
      if (selectedStart.value != null && r.changed.some((s) => s === selectedStart.value)) scheduleInspector()
      break
    }
    case 'observation':
      if (!isCurrent(view, msg)) return
      lastObs.value = msg.obs
      recentObs.value = [msg.obs, ...recentObs.value].slice(0, 100)
      break
    case 'feed_event':
      events.value = [msg.event, ...events.value].slice(0, 200)
      break
    case 'replay.state':
      if (!isCurrent(view, msg)) return
      if (selectedStart.value != null && replay.value && msg.replay.cursor !== replay.value.cursor) scheduleInspector()
      replay.value = msg.replay
      replayEvents.value = msg.events || []
      indicatorRefresh.request() // throttled: values as of the replay cursor and clock
      break
    case 'replay.empty':
      if (!isCurrent(view, msg)) return
      replayEmpty.value = msg
      loading.value = false
      break
    case 'replay.stopped':
      break
    case 'resync':
      if (isCurrent(view, msg)) resubscribe()
      break
    case 'error':
      notice.value = msg.message
      if (isCurrent(view, msg)) loading.value = false
      break
  }
}

// --------------------------------------------------------------- decision API
// In-class Activity 3: capture the visible chart, send it to POST /api/decisions, show the answer.
const canAskDecision = computed(() => !loading.value && candleCount.value > 0 && !decision.busy)
const askDisabledReason = computed(() => (loading.value ? 'Waiting for the chart to load.'
  : candleCount.value ? '' : 'No candles on the chart yet.'))

async function loadDecisions() {
  const sym = symbol.value
  const tf = timeframe.value
  if (!sym) return
  chartPanel.value?.setDecisions([]) // never show another view's markers while loading
  try {
    const rows = await getJSON(`/api/decisions?symbol=${encodeURIComponent(sym)}&timeframe=${tf}&limit=50`)
    if (sym !== symbol.value || tf !== timeframe.value) return
    decision.list = rows
    if (!decision.current || decision.current.symbol !== sym || decision.current.timeframe !== tf) decision.current = rows[0] || null
    chartPanel.value?.setDecisions(rows)
  } catch {
    /* the panel stays empty; asking still works */
  }
}

// Capture the visible chart and the facts the backend needs. Shared by the Decision API button and BabyBot,
// so both send the same snapshot fields. Returns null when no chart is on screen.
async function captureSnapshot() {
  const facts = chartPanel.value?.visibleFacts()
  if (!facts || !candleCount.value) return null
  const shot = await chartPanel.value.capture()
  if (!shot) return null
  return {
    image: shot.dataUrl,
    symbol: view.symbol,
    timeframe: view.timeframe,
    policy: view.policy,
    view_mode: view.mode,
    capture_time_ms: Math.round(view.mode === 'replay' && replay.value ? replay.value.clock_us / 1000 : serverNow.value),
    cutoff_start_ms: facts.cutoff?.meta.start_ms ?? null,
    cutoff_end_ms: facts.cutoff?.meta.end_ms ?? null,
    forming_start_ms: facts.forming?.meta.start_ms ?? null,
    completed_visible: facts.completedVisible,
    feed_state: view.mode === 'replay' ? replay.value?.feed?.state ?? null : ages.value.state,
  }
}

// Show a decision row on the panel and chart only if the chart is still the one it was captured from.
// Returns false for a delayed result that belongs to another ticker, interval, session or data mode.
function applyDecision(row, key) {
  if (!row || key !== contextKey()) return false
  decision.current = row
  decision.list = [row, ...decision.list.filter((d) => d.decision_id !== row.decision_id)]
  chartPanel.value?.setDecisions(decision.list)
  return true
}

async function askDecision() {
  decision.busy = true
  decision.error = null
  const key = contextKey()
  try {
    const body = await captureSnapshot()
    if (!body) return
    let result
    try {
      result = await postJSON('/api/decisions', body)
    } catch (err) {
      // 422: the capture was recorded but not sent; show the stored row and what to recapture.
      if (err instanceof ApiError && err.status === 422 && err.detail?.decision) {
        result = err.detail.decision
        decision.error = err.detail.message
      } else {
        throw err
      }
    }
    applyDecision(result, key)
  } catch (err) {
    decision.error = `Decision request failed: ${err.message}`
  } finally {
    decision.busy = false
  }
}

// ------------------------------------------------------------------ BabyBot chat
// In-class Activity 4. The conversation ID lives only in this page: a reload or New chat starts a new
// conversation, and the backend keeps each conversation's history in RAM.
function newConversationId() {
  return (crypto.randomUUID?.() || `c${Date.now()}${Math.random().toString(16).slice(2)}`).replace(/[^A-Za-z0-9_-]/g, '')
}

const backtestOpen = ref(false)
const pair = ref({ short: 5, long: 20 })
const indicatorValues = shallowRef(null)
const indicatorBar = ref(null)
const paperPanel = ref(null)
let indicatorKey = null
let indicatorSeq = 0 // only the newest request may draw: an older response (e.g. before Apply) is dropped
const indicatorRefresh = createRefresher(() => fetchIndicators(), 1000)

// Part 4.2: SMA pair, crossovers and configured indicators, computed in Python on completed candles only.
// Live: the live book at the wall clock. Replay: only what the replay had released (cursor) at its clock.
async function fetchIndicators() {
  if (!view.symbol || view.mode === 'sample') {
    indicatorValues.value = null
    chartPanel.value?.setIndicators(null)
    return
  }
  const key = contextKey()
  const seq = ++indicatorSeq
  const params = new URLSearchParams({ symbol: view.symbol, timeframe: view.timeframe, policy: view.policy, mode: view.mode })
  if (view.mode === 'replay') {
    if (!replay.value) return
    params.set('cursor', String(replay.value.cursor))
    params.set('clock_us', String(replay.value.clock_us))
  }
  try {
    const v = await getJSON(`/api/indicators/values?${params}`)
    if (key !== contextKey() || seq !== indicatorSeq) return // stale: another symbol/mode or a newer request
    pair.value = v.pair
    indicatorValues.value = v
    chartPanel.value?.setIndicators(v)
  } catch { /* chart stays without indicator lines; the bar shows the settings */ }
}

// Part 4.3: newest completed candle with Python indicator values (the bot's trigger), and the chart capture
// through a given cutoff candle (course prompt 10A).
const botAccountId = ref(null)

// Sticky section bar: jump to a part of the page; the active tab follows the scroll position.
const sections = [
  { id: 'chart', label: 'Chart' },
  { id: 'bot', label: 'AI trading bot' },
  { id: 'paper', label: 'Paper account' },
  { id: 'ask', label: 'Chart question (Activity 3)' },
  { id: 'replay', label: 'Replay & logs' },
]
const activeSection = ref('chart')
function goTo(id) {
  activeSection.value = id
  document.getElementById(`sec-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
function onScroll() {
  let current = 'chart'
  for (const s of sections) {
    const el = document.getElementById(`sec-${s.id}`)
    if (el && el.getBoundingClientRect().top <= 120) current = s.id
  }
  activeSection.value = current
}
window.addEventListener('scroll', onScroll, { passive: true })
const latestCompleted = computed(() => indicatorValues.value?.sma_short?.at(-1)?.start_ms ?? null)
async function captureAt(startMs) {
  return chartPanel.value ? chartPanel.value.captureAt(startMs) : null
}

function onIndicatorsChanged() {
  indicatorRefresh.request(0)
}

const watchlistOpen = ref(false) // In-class Activity 5 view (the live chart keeps running underneath)
const chat = reactive({ open: true, id: newConversationId(), messages: [], busy: false, config: null })
let chatSeq = 0

function chartLabel(snap) {
  if (!snap) return 'no chart captured'
  const t = new Date(snap.capture_time_ms).toISOString().replace('T', ' ').slice(0, 19)
  return `${snap.symbol} · ${snap.timeframe} · ${snap.view_mode} · ${t} UTC`
}

async function sendChat(text) {
  if (chat.busy) return
  chat.busy = true
  const conversationId = chat.id
  const key = contextKey()
  let snapshot = null
  try {
    snapshot = await captureSnapshot() // captured when the message is sent; sent to OpenAI only if assess_chart runs
  } catch { /* the backend tells BabyBot that no chart was captured */ }
  chat.messages.push({ id: ++chatSeq, role: 'user', text, chartLabel: chartLabel(snapshot) })
  try {
    const r = await postJSON('/api/chat', { conversation_id: conversationId, message: text, snapshot,
      account_id: botAccountId.value, symbol: symbol.value })
    if (conversationId !== chat.id) return // New chat was pressed while waiting
    const stale = r.decision ? !applyDecision(r.decision, key) : false
    chat.messages.push({ id: ++chatSeq, role: 'assistant', text: r.reply || '(no text)', tools: r.tool_calls || [],
      decision: r.decision, stale })
  } catch (err) {
    if (conversationId !== chat.id) return
    const d = err instanceof ApiError ? err.detail : null
    if (d?.decision) applyDecision(d.decision, key)
    chat.messages.push({ id: ++chatSeq, role: 'error', text: err.message })
  } finally {
    if (conversationId === chat.id) chat.busy = false
  }
}

function newChat() {
  chat.id = newConversationId()
  chat.messages = []
  chat.busy = false
}

async function loadDecisionConfig() {
  try {
    const h = await getJSON('/api/health')
    decision.config = h.decisions || null
    chat.config = h.chat || null
  } catch { /* shown as "checking…" */ }
}

// ----------------------------------------------------------------- inspector
function onSelect(candle) {
  if (!candle) return
  if (mode.value === 'sample') {
    // CSV rows have no observations behind them: pin the values in the table only.
    selectedCandle.value = candle
    chartPanel.value?.select(candle.meta.start_ms)
    return
  }
  selectedStart.value = candle.meta.start_ms
  selectedCandle.value = candle
  chartPanel.value?.select(candle.meta.start_ms)
  scheduleInspector(0)
}

function moveSelection(step) {
  const all = sortedCandles(view)
  if (!all.length) return
  const current = selectedStart.value ?? selectedCandle.value?.meta?.start_ms ?? null
  let i = all.findIndex((c) => c.meta.start_ms === current)
  if (i < 0) i = all.length
  const next = all[Math.min(all.length - 1, Math.max(0, i + step))]
  onSelect(next)
}

function closeInspector() {
  inspectAbort?.abort()
  inspectRefresh.cancel()
  selectedStart.value = null
  selectedCandle.value = null
  inspect.data = null
  inspect.error = null
  chartPanel.value?.select(null)
}

function scheduleInspector(delay) {
  inspectRefresh.request(delay) // throttled: see lib/refresher.js
}

async function fetchInspector() {
  if (selectedStart.value == null) return
  inspectAbort?.abort()
  const ctrl = new AbortController()
  inspectAbort = ctrl
  inspect.loading = true
  const params = new URLSearchParams({
    symbol: view.symbol, timeframe: view.timeframe, policy: view.policy, start_ms: String(selectedStart.value), mode: view.mode,
  })
  if (view.mode === 'replay' && replay.value) {
    params.set('cursor', String(replay.value.cursor))
    params.set('clock_us', String(replay.value.clock_us))
  }
  try {
    const data = await getJSON(`/api/candles/inspect?${params}`, { signal: ctrl.signal })
    if (ctrl.signal.aborted) return
    inspect.data = data
    inspect.error = null
  } catch (err) {
    if (err.name === 'AbortError') return
    inspect.error = err.status === 404 && view.mode === 'replay'
      ? 'This candle did not exist yet at the replay clock.'
      : err.message
    inspect.data = null
  } finally {
    if (inspectAbort === ctrl) inspect.loading = false
  }
}

function replayInterval() {
  const d = inspect.data
  if (!d) return
  const start = d.candle.meta.start_ms
  const end = d.candle.meta.end_ms
  startReplay({ from_us: (start - 60_000) * 1000, to_us: (end + 90_000) * 1000, speed: 1, autoplay: true })
}

function drillToMinute(startMs) {
  timeframe.value = '1m'
  selectedStart.value = startMs
  if (mode.value === 'replay' && replayRange.value) {
    startReplay({ ...replayRange.value, autoplay: false, seek_us: replay.value?.clock_us ?? null })
  } else {
    subscribeLive()
  }
}

// ------------------------------------------------------------------ controls
function changeSymbol(s) {
  if (s === symbol.value) return
  if (mode.value === 'replay') socket?.send({ op: 'replay.stop', sub: view.sub })
  symbol.value = s
  const inst = instrument.value
  policy.value = inst?.default_policy || 'regular'
  closeInspector()
  selectedCandle.value = null
  recentObs.value = []
  lastObs.value = null
  subscribeLive()
  if (s !== 'SAMPLE') loadRecentObs()
}

function changeTimeframe(tf) {
  if (tf === timeframe.value) return
  timeframe.value = tf
  closeInspector()
  resubscribe()
}

function changePolicy(p) {
  if (p === policy.value) return
  policy.value = p
  closeInspector()
  resubscribe()
}

async function loadRecentObs() {
  const sym = symbol.value
  try {
    const rows = await getJSON(`/api/observations?symbol=${encodeURIComponent(sym)}&limit=60`)
    if (sym === symbol.value) recentObs.value = rows
  } catch {
    /* panel shows live pushes only */
  }
}

function onKey(e) {
  const tag = e.target?.tagName
  if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return
  if (e.key === 'Escape' && selectedStart.value != null && evidenceObs.value == null) closeInspector()
  if (mode.value === 'replay' && e.key === ' ' && tag !== 'BUTTON') {
    e.preventDefault()
    replayControl(replay.value?.playing ? 'pause' : 'play')
  }
}

onMounted(async () => {
  clockTimer = setInterval(() => { now.value = Date.now() }, 250)
  try {
    instruments.value = await getJSON('/api/instruments')
  } catch (err) {
    notice.value = `Backend not reachable (${err.message}). Start FastAPI on port 8000; the page reconnects automatically.`
  }
  const def = instruments.value.find((i) => i.default) || instruments.value[0]
  symbol.value = def?.symbol || 'AAPL'
  policy.value = def?.default_policy || 'regular'
  socket = new LiveSocket(socketUrl(), {
    onMessage,
    onOpen: async () => {
      if (!instruments.value.length) {
        try {
          instruments.value = await getJSON('/api/instruments')
          notice.value = null
        } catch { /* keep notice */ }
      }
      if (!decision.config) loadDecisionConfig()
      resubscribe()
    },
    onState: (s) => {
      link.state = s.state
      link.attempt = s.attempt
      link.nextRetryAt = s.nextRetryAt
      link.lastMessageAt = s.lastMessageAt
    },
  })
  socket.connect()
  loadRecentObs()
  loadDecisionConfig()
  try {
    const ev = await getJSON('/api/feed/events?limit=100')
    events.value = ev.events
  } catch { /* shown as empty */ }
})

onBeforeUnmount(() => {
  window.removeEventListener('scroll', onScroll)
  clearInterval(clockTimer)
  socket?.close()
})
</script>
