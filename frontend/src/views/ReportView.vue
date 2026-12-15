<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { a8lLabel, api, type RunSummary } from '../api'
import type { A8L } from '../contracts'
import { METRIC_LABELS } from '../ui'

const route = useRoute()
const run = ref<RunSummary | null>(null)
const a8l = ref<A8L | null>(null)
const markdown = ref('')
const loading = ref(true)
const error = ref('')
const hasReport = ref(false)
const generating = ref(false)
const runId = computed(() => String(route.params.runId))
const reportTitle = computed(() => {
  if (run.value?.mode !== 'ranking') return '关键词研究报告'
  const rid = Number((run.value?.query as Record<string, unknown>)?.rid)
  return rid === 0
    ? '全站排行榜研究报告'
    : `分区排行榜研究报告 rid=${Number.isFinite(rid) ? rid : '—'}`
})

let requestSeq = 0
async function load() {
  const seq = ++requestSeq
  const target = runId.value
  loading.value = true
  error.value = ''
  run.value = null
  markdown.value = ''
  try {
    const [r, metrics] = await Promise.all([
      api<RunSummary>(`/api/runs/${target}`),
      api<A8L>(`/api/runs/${target}/metrics/a8l`),
    ])
    if (seq !== requestSeq) return
    run.value = r
    a8l.value = metrics
    try {
      const report = await api<{ markdown: string }>(`/api/runs/${target}/report`)
      markdown.value = report.markdown
      hasReport.value = true
    } catch {
      markdown.value = ''
      hasReport.value = false
    }
  } catch (e) {
    if (seq === requestSeq) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}
async function generate() {
  generating.value = true
  error.value = ''
  try {
    await api(`/api/runs/${runId.value}/report`, {
      method: 'POST',
      body: JSON.stringify({ formats: ['md', 'csv', 'jsonl'] }),
    })
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    generating.value = false
  }
}

watch(() => route.params.runId, load, { immediate: true })

type Block =
  | { kind: 'h1' | 'h2' | 'h3' | 'p' | 'li' | 'quote' | 'space'; text: string }
  | { kind: 'table'; rows: string[][] }

function clean(text: string): string {
  return text.replace(/\*\*/g, '').replace(/`/g, '')
}

function cells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, '')
    .replace(/\|$/, '')
    .replace(/\\\|/g, '\u0000')
    .split('|')
    .map((c) => clean(c.trim().split('\u0000').join('|')))
}

const blocks = computed<Block[]>(() => {
  const lines = markdown.value.split('\n')
  const result: Block[] = []
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i]
    if (line.startsWith('|')) {
      const rows: string[][] = []
      while (i < lines.length && lines[i].startsWith('|')) {
        const row = cells(lines[i])
        if (!row.every((cell) => /^:?-{2,}:?$/.test(cell))) rows.push(row)
        i += 1
      }
      i -= 1
      result.push({ kind: 'table', rows })
      continue
    }
    if (line.startsWith('#### ')) result.push({ kind: 'h3', text: clean(line.slice(5)) })
    else if (line.startsWith('### ')) result.push({ kind: 'h3', text: clean(line.slice(4)) })
    else if (line.startsWith('## ')) result.push({ kind: 'h2', text: clean(line.slice(3)) })
    else if (line.startsWith('# ')) result.push({ kind: 'h1', text: clean(line.slice(2)) })
    else if (line.startsWith('> ')) result.push({ kind: 'quote', text: clean(line.slice(2)) })
    else if (line.startsWith('- ')) result.push({ kind: 'li', text: clean(line.slice(2)) })
    else if (line.trim()) result.push({ kind: 'p', text: clean(line) })
    else result.push({ kind: 'space', text: '' })
  }
  return result
})
</script>

<template>
  <div>
    <div class="crumbs">
      <RouterLink to="/">研究任务</RouterLink> /
      <RouterLink :to="`/runs/${runId}`">运行</RouterLink> / <span>报告</span>
    </div>
    <div v-if="loading" class="state loading">正在读取报告…</div>
    <div v-else-if="error" class="state error">
      <strong>无法读取报告</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="load">重试</button>
    </div>
    <template v-else>
      <header class="page-head">
        <div>
          <p class="eyebrow">生成报告</p>
          <h1>{{ reportTitle }}</h1>
          <p class="muted mono">{{ runId }}</p>
        </div>
        <RouterLink class="btn ghost" :to="`/runs/${runId}`">返回运行</RouterLink>
        <RouterLink class="btn ghost" :to="`/runs/${runId}/agent`">Agent 交接</RouterLink>
      </header>
      <section v-if="run" class="metric-row">
        <div class="metric">
          <span :title="METRIC_LABELS.a1.help">基础信息</span
          ><strong>{{ run.metrics.a1 }}/{{ run.metrics.videos }}</strong>
        </div>
        <div class="metric">
          <span :title="METRIC_LABELS.a2.help">互动信号</span
          ><strong>{{ run.metrics.a2 }}/{{ run.metrics.videos }}</strong>
        </div>
        <div class="metric">
          <span :title="METRIC_LABELS.a3.help">内容结构</span
          ><strong>{{ run.metrics.a3 }}/{{ run.metrics.a3_total }}</strong
          ><small v-if="run.metrics.a3_total === 0">暂无可判定结果</small>
        </div>
        <div class="metric">
          <span :title="METRIC_LABELS.a4.help">证据回查</span
          ><strong>{{ run.metrics.a4 }}/{{ run.metrics.videos }}</strong>
        </div>
        <div class="metric">
          <span :title="METRIC_LABELS.a8.help">可用文稿</span
          ><strong>{{ run.metrics.a8 }}/{{ run.metrics.videos }}</strong>
        </div>
        <div class="metric hint">
          <span :title="METRIC_LABELS.a8l.help">语言复核</span
          ><strong v-if="a8l?.applicable">{{ a8l.numerator }}/{{ a8l.denominator }}</strong
          ><strong v-else>{{ a8l ? '不适用' : run ? a8lLabel(run) : '—' }}</strong
          ><small v-if="a8l?.applicable">{{ a8l.status }}</small>
        </div>
      </section>
      <div v-if="!hasReport" class="state error">
        <strong>报告尚未生成</strong>
        <p>先在 Agent 交接页完成收集校验，再生成报告。</p>
        <button class="btn" :disabled="generating" @click="generate">
          {{ generating ? '生成中…' : '生成报告' }}
        </button>
        <RouterLink class="btn ghost" :to="`/runs/${runId}/agent`">打开 Agent 交接</RouterLink>
      </div>
      <article v-if="hasReport" class="report-panel">
        <template v-for="(block, i) in blocks" :key="i">
          <h1 v-if="block.kind === 'h1'">{{ block.text }}</h1>
          <h2 v-else-if="block.kind === 'h2'">{{ block.text }}</h2>
          <h3 v-else-if="block.kind === 'h3'">{{ block.text }}</h3>
          <blockquote v-else-if="block.kind === 'quote'">{{ block.text }}</blockquote>
          <li v-else-if="block.kind === 'li'">{{ block.text }}</li>
          <div v-else-if="block.kind === 'table'" class="report-table-wrap">
            <table>
              <thead v-if="block.rows.length">
                <tr>
                  <th v-for="(cell, ci) in block.rows[0]" :key="ci">{{ cell }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, ri) in block.rows.slice(1)" :key="ri">
                  <td v-for="(cell, ci) in row" :key="ci">{{ cell }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p v-else-if="block.kind === 'p'">{{ block.text }}</p>
          <div v-else class="report-gap"></div>
        </template>
      </article>
    </template>
  </div>
</template>
