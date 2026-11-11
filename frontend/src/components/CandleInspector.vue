<template>
  <aside class="inspector" aria-label="Candle inspector">
    <header class="insp-head">
      <div>
        <h2 class="insp-title">
          {{ timeframe }} candle
          <span v-if="c" class="num">{{ fmtTime(c.meta.start_ms, tz, { seconds: false }) }}–{{ fmtTime(c.meta.end_ms, tz, { seconds: false }) }}</span>
          <span v-if="c" class="muted">&nbsp;{{ tzShort }}</span>
        </h2>
        <p v-if="data" class="insp-asof">
          <template v-if="mode === 'replay'">What the app knew at replay clock {{ fmtTime(Date.parse(data.clock_utc), tz, { millis: true }) }} (cursor {{ data.cursor }})</template>
          <template v-else>Live view as of cursor {{ data.cursor }}</template>
        </p>
      </div>
      <div class="insp-actions">
        <button type="button" class="btn sm" :disabled="!data" @click="$emit('replay-interval')">Replay this interval</button>
        <button type="button" class="btn ghost sm" aria-label="Close inspector" @click="$emit('close')">✕</button>
      </div>
    </header>

    <div v-if="loading && !data" class="insp-state"><span class="spinner" aria-hidden="true"></span> Loading candle evidence…</div>
    <div v-else-if="error" class="insp-state error" role="alert">{{ error }}</div>

    <div v-if="data" class="insp-body" :class="{ refreshing: loading }">
      <section class="insp-section">
        <dl class="kv grid-ohlc">
          <div v-for="k in ['open', 'high', 'low', 'close']" :key="k">
            <dt>{{ k }}</dt>
            <dd class="num big" :data-field="k">{{ fmtPrice(c[k], decimals) }}</dd>
            <dd class="muted small">
              <button v-if="c.meta[k + '_obs_id']" type="button" class="link" @click="$emit('show-obs', c.meta[k + '_obs_id'])">obs #{{ c.meta[k + '_obs_id'] }}</button>
            </dd>
          </div>
          <div>
            <dt>volume</dt>
            <dd class="num big" data-field="volume">{{ c.volume == null ? 'unknown' : fmtNum(c.volume) }}</dd>
            <dd class="muted small">{{ VOLUME_STATUS_TEXT[c.meta.volume_status] || c.meta.volume_status }}</dd>
          </div>
        </dl>
        <dl class="kv rows">
          <div><dt>Interval</dt><dd class="num">{{ data.interval.start_utc }} → {{ data.interval.end_utc }} <span class="muted">[start, end) by source time</span></dd></div>
          <div><dt>Completion</dt><dd>
            <span class="state" :class="c.meta.complete ? 'complete' : 'forming'">{{ c.meta.complete ? 'complete' : 'forming' }}</span>
            <span class="muted"> — complete once the {{ mode === 'replay' ? 'replay' : 'live' }} clock passes the interval end; corrections can still arrive.</span>
          </dd></div>
          <div><dt>Coverage</dt><dd>
            <template v-if="c.meta.minutes_expected > 1">{{ c.meta.minutes_with_data }} of {{ c.meta.minutes_expected }} minutes have data · </template>
            upstream connected {{ c.meta.connected_ratio == null ? 'unknown' : fmtPct(c.meta.connected_ratio) }} of the interval
            <ul v-if="data.coverage_gaps.length" class="gaps">
              <li v-for="g in data.coverage_gaps" :key="g.from_utc">not connected {{ fmtTime(Date.parse(g.from_utc), tz) }}–{{ fmtTime(Date.parse(g.to_utc), tz) }} ({{ g.seconds }} s)</li>
            </ul>
          </dd></div>
          <div><dt>Updates</dt><dd>{{ c.meta.observation_count }} eligible observations · {{ data.excluded.length }} excluded</dd></div>
          <div><dt>Provenance</dt><dd>{{ PROVENANCE[c.meta.provenance] || c.meta.provenance }}</dd></div>
          <div><dt>Session</dt><dd>{{ c.meta.session.label }} · {{ c.meta.session.policy }}<span v-if="c.meta.session.note"> · {{ c.meta.session.note }}</span><span v-if="!c.meta.session.verified" class="warn-text"> · calendar unverified</span></dd></div>
          <div><dt>Aggregation</dt><dd class="num">{{ c.meta.aggregation_version }}</dd></div>
          <div><dt>After close</dt><dd>
            {{ c.meta.revision }} value change(s) after the interval ended
            <span class="muted">({{ c.meta.revision - c.meta.late_revision }} from in-order updates delayed in transit,
            <span :class="{ 'warn-text': c.meta.late_revision }">{{ c.meta.late_revision }} from out-of-order arrivals or corrections</span>)</span>
          </dd></div>
        </dl>
        <ul v-if="c.meta.flags.length" class="flags">
          <li v-for="f in c.meta.flags" :key="f"><span class="tag warn">{{ f }}</span> {{ FLAG_TEXT[f] || '' }}</li>
        </ul>
      </section>

      <section class="insp-section">
        <h3>Volume</h3>
        <template v-if="timeframe === '1m' && vd">
          <p v-if="vd.status === 'derived'">
            Running total at the last update in the minute <b class="num">{{ fmtNum(vd.end_cum) }}</b>
            (<button type="button" class="link" @click="$emit('show-obs', vd.end_obs_id)">obs #{{ vd.end_obs_id }}</button>)
            − running total at the last update before it <b class="num">{{ fmtNum(vd.baseline_cum) }}</b>
            (<button type="button" class="link" @click="$emit('show-obs', vd.baseline_obs_id)">obs #{{ vd.baseline_obs_id }}</button>,
            {{ fmtTime(Date.parse(vd.baseline_time_utc), tz, { millis: true }) }})
            = <b class="num">{{ fmtNum(vd.volume) }}</b> shares.
          </p>
          <p v-if="vd.status === 'derived' && vd.straddle_shares" class="muted">
            Boundary uncertainty: the first update in this minute reported {{ fmtNum(vd.straddle_shares) }} shares traded since
            {{ fmtTime(Date.parse(vd.baseline_time_utc), tz, { millis: true }) }}; some of them may belong to the previous minute.
          </p>
          <p v-if="vd.status === 'unknown'">Unknown: {{ vd.reason }}<span v-if="vd.lower_bound != null"> (at least {{ fmtNum(vd.lower_bound) }} shares between the first and last update in the minute)</span>.</p>
          <p v-if="vd.status === 'reported'">{{ vd.note }}</p>
        </template>
        <p v-else-if="vd">{{ vd.note }}<span v-if="vd.minutes_with_unknown_volume?.length"> · {{ vd.minutes_with_unknown_volume.length }} minute(s) with unknown volume</span></p>
        <p class="muted small">{{ data.instrument.volume_note }}</p>
      </section>

      <section class="insp-section">
        <h3>Contributing observations <span class="muted">({{ data.members_total }}, ordered by source time then arrival)</span></h3>
        <div class="table-scroll">
          <table class="data">
            <thead><tr><th>obs</th><th>role</th><th>source {{ tzShort }}</th><th>received</th><th>lag</th><th>price</th><th>running vol</th><th>notes</th></tr></thead>
            <tbody>
              <tr v-for="o in data.members" :key="o.obs_id" :class="{ hl: o.role }" :data-obs="o.obs_id">
                <td><button type="button" class="link num" :aria-label="`Show SQLite row for observation ${o.obs_id}`" @click="$emit('show-obs', o.obs_id)">#{{ o.obs_id }}</button></td>
                <td>{{ o.role || '' }}</td>
                <td class="num">{{ fmtTime(o.source_time_ms, tz, { millis: true }) }}</td>
                <td class="num">{{ fmtTime(o.receipt_time_us / 1000, tz, { millis: true }) }}</td>
                <td class="num">{{ fmtAge(o.receipt_lag_ms) }}</td>
                <td class="num">{{ fmtPrice(o.price, decimals) }}</td>
                <td class="num">{{ o.cumulative_volume == null ? '—' : fmtNum(o.cumulative_volume) }}</td>
                <td class="small">
                  <span v-if="o.arrived_late" class="tag warn">late {{ fmtAge(o.late_by_ms) }}</span>
                  <span v-if="o.same_time_distinct" class="tag">same-second distinct</span>
                  <span v-if="o.classification === 'revision'" class="tag info">correction r{{ o.revision }} of #{{ o.supersedes }}</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="data.members_total > data.members.length" class="muted small">Showing {{ data.members.length }} of {{ data.members_total }}.</p>
      </section>

      <section v-if="data.excluded.length" class="insp-section">
        <h3>Excluded from this candle</h3>
        <div class="table-scroll">
          <table class="data">
            <thead><tr><th>obs</th><th>source</th><th>received</th><th>reason</th></tr></thead>
            <tbody>
              <tr v-for="o in data.excluded" :key="o.obs_id">
                <td><button type="button" class="link num" @click="$emit('show-obs', o.obs_id)">#{{ o.obs_id }}</button></td>
                <td class="num">{{ fmtTime(o.source_time_ms, tz, { millis: true }) }}</td>
                <td class="num">{{ fmtTime(o.receipt_time_us / 1000, tz, { millis: true }) }}</td>
                <td class="small">{{ o.reason }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section v-if="data.one_minute.length" class="insp-section">
        <h3>One-minute candles in this interval</h3>
        <div class="table-scroll">
          <table class="data">
            <thead><tr><th>minute</th><th>O</th><th>H</th><th>L</th><th>C</th><th>V</th><th></th></tr></thead>
            <tbody>
              <tr v-for="m in data.one_minute" :key="m.meta.start_ms">
                <td class="num">{{ fmtTime(m.meta.start_ms, tz, { seconds: false }) }}</td>
                <td class="num">{{ fmtPrice(m.open, decimals) }}</td><td class="num">{{ fmtPrice(m.high, decimals) }}</td>
                <td class="num">{{ fmtPrice(m.low, decimals) }}</td><td class="num">{{ fmtPrice(m.close, decimals) }}</td>
                <td class="num">{{ m.volume == null ? 'unknown' : fmtNum(m.volume) }}</td>
                <td><button type="button" class="link" @click="$emit('drill', m.meta.start_ms)">open 1m</button></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="insp-section">
        <h3>Revision history</h3>
        <p>{{ forming.length }} change(s) while forming · <b>{{ revisions.length }}</b> after the interval ended</p>
        <ol v-if="revisions.length" class="history">
          <li v-for="h in revisions" :key="h.after_obs_id">
            <span class="tag warn">{{ h.cause }}</span>
            received {{ fmtTime(Date.parse(h.receipt_utc), tz, { millis: true }) }} ·
            <button type="button" class="link" @click="$emit('show-obs', h.after_obs_id)">obs #{{ h.after_obs_id }}</button> →
            <span class="num">O {{ fmtPrice(h.values?.open, decimals) }} H {{ fmtPrice(h.values?.high, decimals) }} L {{ fmtPrice(h.values?.low, decimals) }} C {{ fmtPrice(h.values?.close, decimals) }} V {{ h.values?.volume ?? 'unknown' }}</span>
          </li>
        </ol>
        <details v-if="forming.length">
          <summary>Show the {{ forming.length }} forming updates</summary>
          <ol class="history compact">
            <li v-for="(h, i) in data.history" :key="i">
              <template v-if="h.truncated">… {{ h.truncated }} more …</template>
              <template v-else>
                {{ fmtTime(Date.parse(h.receipt_utc), tz, { millis: true }) }} · #{{ h.after_obs_id }} · {{ h.cause }} →
                <span class="num">C {{ fmtPrice(h.values?.close, decimals) }} V {{ h.values?.volume ?? 'unknown' }}</span>
              </template>
            </li>
          </ol>
        </details>
      </section>

      <section class="insp-section">
        <h3>Database evidence</h3>
        <p class="small">Reproduce this candle from SQLite:</p>
        <pre class="code">{{ data.sql.query }}</pre>
        <pre class="code small">{{ JSON.stringify(data.sql.params) }}</pre>
        <p class="muted small">{{ data.sql.note }}</p>
        <p class="small">From the backend folder: <code>python -m app.cli candle {{ data.sql.params.symbol }} {{ c.timestamp }} --timeframe {{ timeframe }} --policy {{ c.meta.session.policy }} --cursor {{ data.cursor }}</code></p>
      </section>
    </div>
  </aside>
</template>

<script setup>
import { computed } from 'vue'
import { ET, FLAG_TEXT, VOLUME_STATUS_TEXT, fmtAge, fmtNum, fmtPct, fmtPrice, fmtTime } from '../lib/format.js'

const props = defineProps({
  data: Object, loading: Boolean, error: String, mode: String, tz: String, decimals: Number, timeframe: String, replay: Object,
})
defineEmits(['close', 'show-obs', 'replay-interval', 'drill'])

const PROVENANCE = {
  yahoo_stream_aggregated: 'Aggregated locally from recorded Yahoo stream updates (sampled, not every exchange trade)',
  csv_sample_synthetic: 'Synthetic CSV sample (course practice data)',
  mixed: 'Mixed sources',
}
const c = computed(() => props.data?.candle || null)
const vd = computed(() => c.value?.meta?.volume_detail || null)
const tzShort = computed(() => (props.tz === ET ? 'ET' : props.tz))
const revisions = computed(() => (props.data?.history || []).filter((h) => h.after_completion))
const forming = computed(() => (props.data?.history || []).filter((h) => !h.truncated && !h.after_completion))
</script>
