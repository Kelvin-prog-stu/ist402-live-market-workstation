<template>
  <aside class="chat" aria-label="Chart assistant">
    <header class="c-head">
      <div>
        <h2>Chart assistant <span class="who">BabyBot</span></h2>
        <p class="muted small">
          {{ config ? `${config.model} · ${config.configured === 'yes' ? 'key configured' : 'ANTHROPIC_API_KEY not set'}` : 'checking…' }}
          · history in backend memory
        </p>
      </div>
      <div class="c-actions">
        <button type="button" class="btn sm" :disabled="busy" @click="$emit('new-chat')">New chat</button>
        <button type="button" class="btn ghost sm" aria-label="Close chart assistant" @click="$emit('close')">✕</button>
      </div>
    </header>

    <details class="examples">
      <summary>Example questions</summary>
      <button v-for="q in EXAMPLES" :key="q" type="button" class="ex" :disabled="busy" @click="$emit('send', q)">{{ q }}</button>
    </details>

    <div ref="log" class="log" aria-live="polite">
      <p v-if="!messages.length" class="muted small empty">
        Ask what LONG, SHORT or WAIT mean, or ask BabyBot to assess the chart on screen. The chart is captured when
        you send a message; only an assessment request sends it to the Decision API. Analysis only — no orders.
      </p>
      <div v-for="m in messages" :key="m.id" class="msg" :class="m.role">
        <template v-if="m.role === 'user'">
          <div class="who-line">You</div>
          <div class="body">{{ m.text }}</div>
          <div v-if="m.chartLabel" class="tag">{{ m.chartLabel }}</div>
        </template>
        <template v-else-if="m.role === 'assistant'">
          <div class="who-line">BabyBot</div>
          <div class="body" v-html="inlineMarkdown(m.text)"></div>
          <div v-if="m.decision" class="result" :class="`st-${m.decision.status}`">
            {{ decisionLabel(m.decision) }}
            <span class="muted"> · {{ m.decision.symbol }} {{ m.decision.timeframe }} · decision #{{ m.decision.decision_id }}</span>
            <span v-if="m.stale" class="warn-text"> · not shown on the chart (the chart changed while waiting)</span>
          </div>
          <details class="tools">
            <summary>Tool calls ({{ m.tools.length }})</summary>
            <p v-if="!m.tools.length" class="muted small">No tool calls.</p>
            <ol>
              <li v-for="(t, i) in m.tools" :key="i" :class="{ error: t.is_error }">
                <code>{{ t.name }}</code><span v-if="t.is_error" class="warn-text"> · error</span>
                <pre>{{ pretty(t.result) }}</pre>
              </li>
            </ol>
          </details>
        </template>
        <template v-else>
          <div class="who-line">Error</div>
          <div class="body err">{{ m.text }}</div>
        </template>
      </div>
      <div v-if="busy" class="msg assistant pending"><span class="spinner" aria-hidden="true"></span> BabyBot is answering…</div>
    </div>

    <form class="compose" @submit.prevent="submit">
      <label for="chat-input" class="small muted">Your question</label>
      <textarea id="chat-input" v-model="draft" rows="3" maxlength="4000" :disabled="busy"
        placeholder="e.g. What does WAIT mean in this app?" @keydown.enter.exact.prevent="submit"></textarea>
      <button type="submit" class="btn primary" :disabled="busy || !draft.trim()">Send</button>
    </form>
  </aside>
</template>

<script setup>
import { nextTick, ref, watch } from 'vue'
import { decisionLabel } from '../lib/decision.js'

// Model replies may use **bold** and `code`. Escape everything first, then turn only those two marks into tags,
// so no model text can inject HTML.
function inlineMarkdown(text) {
  const esc = String(text ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;')
  return esc.replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>').replace(/`([^`\n]+)`/g, '<code>$1</code>')
}

const EXAMPLES = [
  'What does WAIT mean in this app?',
  "Run the decision on the chart I'm looking at. What do you recommend?",
  'Run a new decision for this chart and compare it with the earlier assessment.',
  'Should I wait?',
]

const props = defineProps({ messages: { type: Array, default: () => [] }, busy: Boolean, config: Object })
const emit = defineEmits(['send', 'new-chat', 'close'])
const draft = ref('')
const log = ref(null)

function submit() {
  const text = draft.value.trim()
  if (!text || props.busy) return
  emit('send', text)
  draft.value = ''
}

function pretty(result) {
  try {
    return JSON.stringify(JSON.parse(result), null, 2)
  } catch {
    return String(result)
  }
}

watch(() => [props.messages.length, props.busy], async () => {
  await nextTick()
  if (log.value) log.value.scrollTop = log.value.scrollHeight
})
</script>

<style scoped>
.chat { display: flex; flex-direction: column; min-height: 0; overflow: hidden;
  background: var(--surface); border-left: 1px solid var(--line-2); }
.c-head { display: flex; justify-content: space-between; gap: 8px; padding: 10px 12px 6px; border-bottom: 1px solid var(--line); }
h2 { margin: 0; font-size: 14px; }
.who { font-size: 11px; color: var(--accent); margin-left: 6px; font-weight: 600; }
.small { font-size: 11.5px; margin: 2px 0 0; }
.c-actions { display: flex; gap: 4px; align-items: flex-start; }
.examples { padding: 6px 12px; font-size: 12px; border-bottom: 1px solid var(--line); }
.examples summary { cursor: pointer; color: var(--ink-2); }
.ex { display: block; width: 100%; text-align: left; margin-top: 4px; background: var(--surface-2); border: 1px solid var(--line);
  color: var(--ink-2); border-radius: var(--radius-sm); padding: 4px 8px; font-size: 12px; cursor: pointer; }
.ex:hover:not(:disabled) { border-color: var(--accent); color: var(--ink); }
.log { flex: 1; overflow-y: auto; padding: 8px 12px; min-height: 160px; }
.empty { margin-top: 6px; }
.msg { margin: 8px 0; padding: 8px 10px; border-radius: var(--radius-sm); font-size: 12.5px; }
.msg.user { background: var(--surface-2); border: 1px solid var(--line); }
.msg.assistant { border-left: 3px solid var(--accent); background: rgba(138, 123, 240, 0.06); }
.msg.error { border-left: 3px solid var(--danger); background: var(--danger-soft); }
.msg.pending { color: var(--ink-3); display: flex; gap: 8px; align-items: center; }
.who-line { font-weight: 700; font-size: 11.5px; margin-bottom: 2px; }
.body { white-space: pre-wrap; line-height: 1.45; }
.body.err { color: #ffb3b3; }
.tag { margin-top: 4px; font-size: 10.5px; color: var(--ink-3); font-family: var(--font-mono); }
.result { margin-top: 6px; font-family: var(--font-mono); font-size: 12px; font-weight: 700; }
.result:not(.st-answered) { color: var(--warn); }
.tools { margin-top: 6px; font-size: 11.5px; }
.tools summary { cursor: pointer; color: var(--ink-2); }
.tools ol { margin: 4px 0 0; padding-left: 18px; }
.tools li.error code { color: var(--warn); }
.tools pre { margin: 3px 0 6px; padding: 6px; background: var(--surface); font-size: 10.5px; white-space: pre-wrap;
  max-height: 220px; overflow-y: auto; }
.compose { display: grid; gap: 4px; padding: 8px 12px 12px; border-top: 1px solid var(--line); }
textarea { resize: vertical; background: var(--surface-2); color: var(--ink); border: 1px solid var(--line-2);
  border-radius: var(--radius-sm); padding: 6px 8px; font: inherit; font-size: 12.5px; }
textarea:focus { outline: 2px solid var(--accent); outline-offset: 0; }
.compose .btn { justify-self: end; }
@media (max-width: 1100px) { .chat { position: static; max-height: 70vh; border-left: 0; border-top: 1px solid var(--line-2); } }
</style>
