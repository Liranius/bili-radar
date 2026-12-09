<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { a8lLabel, api, type RunSummary } from '../api'

type Response = { runs: RunSummary[]; budget: { used: number; daily_limit: number; remaining: number; stopped: boolean; stop_reason: string | null } }
const data = ref<Response | null>(null)
const error = ref('')
const loading = ref(true)

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api<Response>('/api/runs')
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}
onMounted(load)

function modeLabel(run: RunSummary) {
  if (run.mode !== 'ranking') return '关键词'
  const rid = Number((run.query as Record<string, unknown>).rid)
  return rid === 0 ? '全站排行榜' : `分区排行榜 rid=${Number.isFinite(rid) ? rid : '—'}`
}
function coverageLabel(run: RunSummary) {
  const c = run.coverage as Record<string, any>
  if (c.value === 'empty') return '空快照'
  if (run.mode === 'keyword') {
    const truncated = c.platform_truncated ? ' · 平台截断' : ''
    return `${c.value ?? '—'} / ${c.stop_reason ?? '—'} · 候选 ${c.candidate_count ?? '—'} · 入选 ${c.selected_count ?? run.counts.videos}${truncated}`
  }
  return `${c.returned ?? '—'} 返回 / ${c.candidate_count ?? '—'} 候选 / ${c.selected_count ?? '—'} 入选`
}
</script>

<template>
  <div>
    <header class="page-head">
      <div>
        <p class="eyebrow">M1–M4 已签收</p>
        <h1>研究任务中心</h1>
        <p class="muted">本地只读工作台 · 浏览历史运行、报告与视频分析</p>
      </div>
      <button class="btn ghost" @click="load">刷新</button>
    </header>

    <div v-if="loading" class="grid cards">
      <div class="card skeleton" v-for="i in 4" :key="i"></div>
    </div>
    <div v-else-if="error" class="state error">
      <strong>无法加载运行列表</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="load">重试</button>
    </div>
    <template v-else-if="data">
      <section class="stats">
        <div class="stat">
          <span>任务</span>
          <strong>{{ data.runs.length }}</strong>
          <small>历史运行</small>
        </div>
        <div class="stat">
          <span>今日请求</span>
          <strong>{{ data.budget.used }}<em>/{{ data.budget.daily_limit }}</em></strong>
          <small>{{ data.budget.stopped ? '已停止：' + data.budget.stop_reason : '剩余 ' + data.budget.remaining }}</small>
        </div>
        <div class="stat">
          <span>待分析</span>
          <strong>{{ data.runs.reduce((n, r) => n + (r.counts.pending || 0), 0) }}</strong>
          <small>W1 只读展示</small>
        </div>
        <div class="stat">
          <span>A8-L</span>
          <strong class="muted-strong">W2</strong>
          <small>复核模块接入后计算</small>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <h2>最近研究</h2>
          <span class="muted">{{ data.runs.length }} 个运行</span>
        </div>
        <div v-if="!data.runs.length" class="state empty">
          <strong>还没有研究运行</strong>
          <p>W1 先浏览历史运行；新建研究将在 W3 接入。</p>
        </div>
        <div v-else class="run-list">
          <article v-for="run in data.runs" :key="run.run_id" class="run-card">
            <div class="run-main">
              <div class="run-title-row">
                <span class="badge">{{ modeLabel(run) }}</span>
                <code class="run-id">{{ run.run_id }}</code>
              </div>
              <h3>{{ run.mode === 'ranking' ? '排行榜快照研究' : String(run.query.keyword || '关键词研究') }}</h3>
              <p class="muted">{{ coverageLabel(run) }} · {{ run.snapshot_at || run.created_at || '时间未知' }}</p>
              <div class="chips">
                <span>视频 {{ run.counts.videos }}</span>
                <span>通过 {{ run.counts.accepted }}</span>
                <span>A1 {{ run.metrics.a1 }}/{{ run.metrics.videos }}</span>
                <span>A4 {{ run.metrics.a4 }}/{{ run.metrics.videos }}</span>
                <span>A8 {{ run.metrics.a8 }}/{{ run.metrics.videos }}</span>
                <span class="warn">A8-L {{ a8lLabel(run) }}</span>
              </div>
            </div>
            <div class="run-actions">
              <RouterLink class="btn" :to="`/runs/${run.run_id}`">打开</RouterLink>
              <RouterLink v-if="run.has_report && run.report_valid" class="btn ghost" :to="`/runs/${run.run_id}/report`">报告</RouterLink>
              <span v-else-if="run.has_report" class="pill warn">报告过期</span>
            </div>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>
