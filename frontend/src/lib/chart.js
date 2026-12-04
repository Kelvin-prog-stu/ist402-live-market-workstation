// Thin adapter over TradingView Lightweight Charts 5.2.1 (Apache-2.0).
// Attribution: the library's TradingView logo (layout.attributionLogo) stays on,
// and the page footer links to https://www.tradingview.com/ and the docs.
//
// Time values: the backend sends meta.time = candle start in UTC seconds; the
// chart is told those are UTC and every label is formatted in the display zone.

import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  TickMarkType,
  createChart,
  createSeriesMarkers,
} from 'lightweight-charts'
import { decisionMarker } from './decision.js'
import { fmtDate, fmtTime } from './format.js'

function css(name, fallback) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return v || fallback
}

function rgba(hex, a) {
  const h = hex.replace('#', '')
  const n = parseInt(h.length === 3 ? h.split('').map((c) => c + c).join('') : h, 16)
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`
}

function gapText(ms) {
  const min = Math.round(ms / 60_000)
  return min >= 60 ? `${Math.floor(min / 60)}h${String(min % 60).padStart(2, '0')}m` : `${min}m`
}

// Bars to scroll so the bar at logical `index` sits at least `margin` bars inside the visible
// logical range (negative = towards older bars); 0 when it is already in view.
export function revealShift(index, range, margin = 1) {
  if (index < 0 || !range) return 0
  if (index - margin < range.from) return index - margin - range.from
  if (index + margin > range.to) return index + margin - range.to
  return 0
}

function palette() {
  return {
    surface: css('--surface', '#15181d'),
    surface3: css('--surface-3', '#232830'),
    line: css('--line', '#2a3039'),
    line2: css('--line-2', '#3a424e'),
    ink3: css('--ink-3', '#7d8693'),
    grid: css('--chart-grid', 'rgba(231,234,238,0.06)'),
    bull: css('--bull', '#12a085'),
    bear: css('--bear', '#e0685a'),
    accent: css('--accent', '#8a7bf0'),
    warn: css('--warn', '#e0a73c'),
    mono: css('--font-mono', 'monospace'),
  }
}

export class ChartAdapter {
  constructor(el, { tz, onHover, onClick, onRangeChange }) {
    this.tz = tz
    this.p = palette()
    const p = this.p
    this.byStart = new Map()
    this.data = []
    this.selected = null
    this.decisions = []
    this.crossings = [] // confirmed SMA crossovers from Python: [{start_ms, side}]
    this.indicatorSeries = new Map() // key -> line series
    this.hideOverlays = false // true while capturing a PNG for the Decision API
    this.chart = createChart(el, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: p.surface },
        textColor: p.ink3,
        fontFamily: p.mono,
        fontSize: 11,
        attributionLogo: true,
        panes: { separatorColor: p.line, separatorHoverColor: p.line2, enableResize: true },
      },
      grid: { vertLines: { color: p.grid }, horzLines: { color: p.grid } },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: { color: p.ink3, style: LineStyle.Dashed, labelBackgroundColor: p.surface3 },
        horzLine: { color: p.ink3, style: LineStyle.Dashed, labelBackgroundColor: p.surface3 },
      },
      rightPriceScale: { borderColor: p.line },
      timeScale: {
        borderColor: p.line,
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 6,
        barSpacing: 9,
        // Without a cap, a view opened on one or two bars zooms to ~200 px per bar and keeps that
        // spacing as bars arrive, so older candles slide off screen. Few bars now sit at the right edge.
        maxBarSpacing: 48,
        tickMarkFormatter: (t, type) => this._tick(t, type),
      },
      localization: { timeFormatter: (t) => `${fmtDate(t * 1000, this.tz)} ${fmtTime(t * 1000, this.tz, { seconds: false })}` },
    })
    this.candles = this.chart.addSeries(CandlestickSeries, {
      upColor: p.bull,
      downColor: p.bear,
      borderUpColor: p.bull,
      borderDownColor: p.bear,
      wickUpColor: p.bull,
      wickDownColor: p.bear,
      priceLineStyle: LineStyle.Dotted,
    })
    this.volume = this.chart.addSeries(
      HistogramSeries,
      { priceFormat: { type: 'volume' }, priceLineVisible: false, lastValueVisible: false },
      1,
    )
    this.chart.panes()[1]?.setHeight(110)
    // Part 4.2: short/long SMA lines over the candles (values computed in Python on completed candles only).
    const line = { lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }
    this.smaShort = this.chart.addSeries(LineSeries, { ...line, color: css('--sma-short', '#e0a73c') })
    this.smaLong = this.chart.addSeries(LineSeries, { ...line, color: css('--sma-long', '#5aa9e6') })
    this.markers = createSeriesMarkers(this.candles, [])
    this.chart.subscribeCrosshairMove((param) => {
      onHover?.(param.time != null ? this.byStart.get(param.time * 1000) || null : null)
    })
    this.chart.subscribeClick((param) => {
      if (param.time != null) onClick?.(this.byStart.get(param.time * 1000) || null)
    })
    this.chart.timeScale().subscribeVisibleLogicalRangeChange((range) => onRangeChange?.(this._atLatest(range)))
  }

  _tick(t, type) {
    const ms = t * 1000
    if (type === TickMarkType.Year || type === TickMarkType.Month || type === TickMarkType.DayOfMonth) {
      return new Intl.DateTimeFormat('en-US', { timeZone: this.tz, month: 'short', day: 'numeric' }).format(ms)
    }
    return fmtTime(ms, this.tz, { seconds: type === TickMarkType.TimeWithSeconds })
  }

  _bar(c) {
    const forming = !c.meta.complete
    const up = c.close >= c.open
    const base = up ? this.p.bull : this.p.bear
    const bar = { time: c.meta.time, open: c.open, high: c.high, low: c.low, close: c.close }
    if (forming) {
      // A forming bar is drawn hollow-bodied (translucent fill) and labelled by a marker.
      bar.color = rgba(base, 0.28)
      bar.borderColor = base
      bar.wickColor = base
    }
    return bar
  }

  _vol(c) {
    if (c.volume == null) return { time: c.meta.time } // unknown volume: no bar, never a zero bar
    const status = c.meta.volume_status
    let color
    if (status === 'partial') color = rgba(this.p.warn, 0.55)
    else color = rgba(c.close >= c.open ? this.p.bull : this.p.bear, c.meta.complete ? 0.5 : 0.3)
    return { time: c.meta.time, value: c.volume, color }
  }

  setAll(candles, { keepRange = false } = {}) {
    // keepRange (reconnect / resync of the same view): setData keeps the current bar
    // spacing and right-edge offset, so the user's zoom and scroll survive.
    this.data = candles
    this.byStart = new Map(candles.map((c) => [c.meta.start_ms, c]))
    this.candles.setData(candles.map((c) => this._bar(c)))
    this.volume.setData(candles.map((c) => this._vol(c)))
    if (!keepRange && candles.length) {
      const n = candles.length
      const shown = Math.min(n, 120)
      this.chart.timeScale().setVisibleLogicalRange({ from: n - shown - 0.5, to: n - 0.5 + Math.max(3, shown * 0.08) })
    }
    this._markers()
  }

  applyChanged(changed, removed, allSorted) {
    if (removed.length) {
      this.setAll(allSorted, { keepRange: true })
      return
    }
    const last = this.data.length ? this.data[this.data.length - 1].meta.start_ms : -Infinity
    const ordered = [...changed].sort((a, b) => a.meta.start_ms - b.meta.start_ms)
    for (const c of ordered) {
      const historical = c.meta.start_ms < last
      this.candles.update(this._bar(c), historical)
      this.volume.update(this._vol(c), historical)
    }
    this.data = allSorted
    this.byStart = new Map(allSorted.map((c) => [c.meta.start_ms, c]))
    this._markers()
  }

  select(startMs) {
    this.selected = startMs
    this._markers()
    this._reveal(startMs)
  }

  // Scroll just enough to keep the selected candle on screen (keyboard selection can move past the
  // edge of the view). A candle that is already visible leaves the user's zoom and scroll unchanged.
  _reveal(startMs) {
    if (startMs == null) return
    const ts = this.chart.timeScale()
    const r = ts.getVisibleLogicalRange()
    const shift = revealShift(this.data.findIndex((c) => c.meta.start_ms === startMs), r)
    if (shift) ts.setVisibleLogicalRange({ from: r.from + shift, to: r.to + shift })
  }

  _markers() {
    const m = []
    for (const c of this.data) {
      // Mark only revisions that rewrote earlier data (out-of-order arrival or provider correction);
      // ordinary post-close updates delayed by transport lag are listed in the inspector instead.
      if (c.meta.late_revision > 0) {
        m.push({ time: c.meta.time, position: 'belowBar', color: this.p.warn, shape: 'circle', text: `R${c.meta.late_revision}` })
      }
    }
    // Lightweight Charts spaces bars by index, so a pause in the data would look continuous. Within one
    // display-local day, label the first bar after a pause longer than max(2 intervals, 5 min). No bars are invented.
    for (let i = 1; i < this.data.length; i++) {
      const prev = this.data[i - 1]
      const c = this.data[i]
      const len = prev.meta.end_ms - prev.meta.start_ms
      const gap = c.meta.start_ms - prev.meta.end_ms
      if (len < 86_400_000 && gap >= Math.max(2 * len, 300_000) &&
          fmtDate(prev.meta.start_ms, this.tz) === fmtDate(c.meta.start_ms, this.tz)) {
        m.push({ time: c.meta.time, position: 'aboveBar', color: this.p.ink3, shape: 'circle', text: `gap ${gapText(gap)}` })
      }
    }
    if (this.cutoffMark != null) {
      m.push({ time: this.cutoffMark, position: 'aboveBar', color: '#f2f4f7', shape: 'arrowDown', text: 'cutoff' })
    }
    const last = this.data[this.data.length - 1]
    if (last && !last.meta.complete && this.cutoffMark == null) {
      m.push({ time: last.meta.time, position: 'aboveBar', color: this.p.ink3, shape: 'square', text: 'forming' })
    }
    if (!this.hideOverlays) {
      for (const x of this.crossings) {
        if (!this.byStart.has(x.start_ms)) continue
        m.push(x.side === 'up'
          ? { time: x.start_ms / 1000, position: 'belowBar', color: this.p.bull, shape: 'arrowUp', text: 'SMA ↑' }
          : { time: x.start_ms / 1000, position: 'aboveBar', color: this.p.bear, shape: 'arrowDown', text: 'SMA ↓' })
      }
    }
    if (!this.hideOverlays) {
      // Earlier answers are drawn on their captured candle, but never shown to the model in a new capture.
      for (const d of this.decisions) {
        const mk = decisionMarker(d, this.p)
        if (mk && this.byStart.has(d.cutoff_start_ms)) m.push(mk)
      }
    }
    if (!this.hideOverlays && this.selected != null && this.byStart.has(this.selected)) {
      m.push({ time: this.selected / 1000, position: 'aboveBar', color: this.p.accent, shape: 'arrowDown', text: 'pinned' })
    }
    m.sort((a, b) => a.time - b.time)
    this.markers.setMarkers(m)
  }

  // values: response of GET /api/indicators/values. Gaps (warm-up) are left empty, never drawn as zero.
  setIndicators(values) {
    const pts = (rows) => rows.map((r) => (r.value == null ? { time: r.start_ms / 1000 } : { time: r.start_ms / 1000, value: Number(r.value) }))
    this.smaShort.setData(values ? pts(values.sma_short) : [])
    this.smaLong.setData(values ? pts(values.sma_long) : [])
    this.crossings = values ? values.crossovers : []
    const keep = new Set()
    for (const ind of values?.indicators || []) {
      const key = `cfg${ind.config_id}`
      keep.add(key)
      let series = this.indicatorSeries.get(key)
      if (!series) {
        const colors = ['#c38cf0', '#4fd1b4', '#f08ca8', '#a3d95b']
        series = this.chart.addSeries(LineSeries, {
          lineWidth: 1.5, priceLineVisible: false, color: colors[this.indicatorSeries.size % colors.length],
          title: ind.name,
        }, ind.overlay ? 0 : 2)
        this.indicatorSeries.set(key, series)
      }
      series.setData(pts(ind.values || []))
    }
    for (const [key, series] of this.indicatorSeries) {
      if (!keep.has(key)) {
        this.chart.removeSeries(series)
        this.indicatorSeries.delete(key)
      }
    }
    this._markers()
  }

  setDecisions(list) {
    this.decisions = list || []
    this._markers()
  }

  // What the visible chart shows: the last completed candle (the cutoff), a visible forming candle,
  // and how many completed candles are on screen. These facts go with the PNG as context.
  visibleFacts() {
    const r = this.chart.timeScale().getVisibleLogicalRange()
    if (!r || !this.data.length) return { cutoff: null, forming: null, completedVisible: 0 }
    const from = Math.max(0, Math.ceil(r.from))
    const to = Math.min(this.data.length - 1, Math.floor(r.to))
    const shown = from <= to ? this.data.slice(from, to + 1) : []
    const completed = shown.filter((c) => c.meta.complete)
    const formingBar = shown.find((c) => !c.meta.complete) || null
    return { cutoff: completed.at(-1) || null, forming: formingBar, completedVisible: completed.length }
  }

  // PNG of the chart only (both panes, axes and the library's attribution). Decision and pinned
  // markers and the crosshair are hidden for the capture so the model sees the market data alone.
  async capture() {
    this.hideOverlays = true
    this._markers()
    const lines = [this.smaShort, this.smaLong, ...this.indicatorSeries.values()]
    for (const l of lines) l.applyOptions({ visible: false })
    this.chart.clearCrosshairPosition()
    try {
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      const canvas = this.chart.takeScreenshot()
      return { dataUrl: canvas.toDataURL('image/png'), width: canvas.width, height: canvas.height }
    } finally {
      this.hideOverlays = false
      for (const l of lines) l.applyOptions({ visible: true })
      this._markers()
    }
  }

  // Part 4.3 (course prompt 10A): PNG of the chart THROUGH a cutoff candle. The view is scrolled so the cutoff
  // candle is the last bar shown (later and forming candles are outside the image), the SMA lines stay visible,
  // and the cutoff candle gets a "cutoff" marker. Decision and selection markers are hidden. Restored afterwards.
  async captureAt(cutoffStartMs, bars = 45) {
    const i = this.data.findIndex((c) => c.meta.start_ms === cutoffStartMs)
    if (i < 0) return null
    const ts = this.chart.timeScale()
    const saved = ts.getVisibleLogicalRange()
    this.hideOverlays = true
    this.cutoffMark = this.data[i].meta.time
    this._markers()
    this.chart.clearCrosshairPosition()
    // The last-price label and line show the newest price, which may be after the cutoff: hide them too.
    const priceOpts = { lastValueVisible: false, priceLineVisible: false }
    this.candles.applyOptions(priceOpts)
    try {
      ts.setVisibleLogicalRange({ from: i - bars + 1, to: i + 0.45 })
      // two frames to redraw; a timer fallback because a hidden tab pauses requestAnimationFrame (automation)
      await new Promise((resolve) => { requestAnimationFrame(() => requestAnimationFrame(resolve)); setTimeout(resolve, 400) })
      const canvas = this.chart.takeScreenshot()
      return { dataUrl: canvas.toDataURL('image/png'), width: canvas.width, height: canvas.height }
    } finally {
      this.hideOverlays = false
      this.cutoffMark = null
      this.candles.applyOptions({ lastValueVisible: true, priceLineVisible: true })
      if (saved) ts.setVisibleLogicalRange(saved)
      this._markers()
    }
  }

  _atLatest(range) {
    if (!range || !this.data.length) return true
    return range.to >= this.data.length - 1.5
  }

  jumpToLatest() {
    this.chart.timeScale().scrollToRealTime()
  }

  destroy() {
    this.chart.remove()
  }
}
