<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { a8lLabel, api, fmtDuration, fmtNumber, type RunSummary, type VideoRow } from '../api'

const route = useRoute()
const run = ref<RunSummary | null>(null)
const videos = ref<VideoRow[]>([])
const a8l = ref<any>(null)
const reviewLabels: Record<string, string> = {
  pending: '待复核', language_done: '待质量', done: '已完成', stale: '已过期',
}
const loading = ref(true)
const error = ref('')
const filter = ref('all')
const query = ref('')

const runId = computed(() => String(route.params.runId))
const rankingRid = computed(() => Number((run.value?.query as Record<string, unknown>)?.rid))
const rankingScope = computed(() => run.value?.mode === 'ranking'
  ? (rankingRid.value === 0 ? '全站排行榜' : `分区排行榜 rid=${Number.isFinite(rankingRid.value) ? rankingRid.value : '—'}`)
  : '关键词研究')
const filtered = computed(() => videos.value.filter((row) => {
  const okFilter = filter.value === 'all'
    || (filter.value === 'awaiting' && !row.analysis)
    || (filter.value === 'failed' && row.degraded.length)
    || (filter.value === 'transcript' && row.transcript_state !== 'ok')
  const q = query.value.trim().toLowerCase()
  return okFilter && (!q || row.title.toLowerCase().includes(q) || row.bvid.toLowerCase().includes(q))
}))

let requestSeq = 0
async function load() {
  const seq = ++requestSeq
  const target = runId.value
  loading.value = true
  error.value = ''
  run.value = null
  videos.value = []
  try {
    const [r, v, metrics] = await Promise.all([
      api<RunSummary>(`/api/runs/${target}`),
      api<{ videos: VideoRow[] }>(`/api/runs/${target}/videos`),
      api<any>(`/api/runs/${target}/metrics/a8l`),
    ])
    if (seq !== requestSeq) return
    run.value = r
    videos.value = v.videos
    a8l.value = metrics
  } catch (e) {
    if (seq === requestSeq) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}
watch(() => route.params.runId, load, { immediate: true })

function stageStatus(stage: unknown) {
  return (stage as Record<string, unknown> | null)?.status || '记录'
}

const coverageText = computed(() => {
  const c = (run.value?.coverage || {}) as Record<string, any>
  if (run.value?.mode === 'keyword') {
    return `${c.value ?? '—'} / ${c.stop_reason ?? '—'} · 候选 ${c.candidate_count ?? '—'} · 入选 ${c.selected_count ?? run.value?.counts.videos ?? '—'}${c.platform_truncated ? ' · 平台截断' : ''}`
  }
  return `${c.value ?? '—'} / ${c.stop_reason ?? '—'} · 返回 ${c.returned ?? '—'} · 候选 ${c.candidate_count ?? '—'} · 入选 ${c.selected_count ?? '—'}`
})
</script>

<template>
  <div>
    <div class="crumbs"><RouterLink to="/">研究任务</RouterLink> / <span>{{ runId }}</span></div>
    <div v-if="loading" class="state loading">正在读取运行摘要…</div>
    <div v-else-if="error" class="state error"><strong>无法打开运行</strong><p>{{ error }}</p><button class="btn" @click="load">重试</button></div>
    <template v-else-if="run">
      <header class="page-head">
        <div>
          <p class="eyebrow">{{ run.mode === 'ranking' ? rankingScope + ' 快照' : rankingScope }}</p>
          <h1>{{ run.mode === 'ranking' ? rankingScope : String(run.query.keyword || '关键词研究') }}</h1>
          <p class="muted mono">{{ run.run_id }}</p>
        </div>
        <div class="actions">
          <RouterLink class="btn ghost" :to="`/runs/${runId}/reviews`">复核中心</RouterLink>
        <RouterLink class="btn ghost" :to="`/runs/${runId}/agent`">Agent 交接</RouterLink>
          <RouterLink v-if="run.report_valid" class="btn" :to="`/runs/${runId}/report`">查看报告</RouterLink>
          <span v-else-if="run.has_report" class="pill warn">报告过期，等待重新生成</span>
          <button class="btn ghost" @click="load">刷新</button>
        </div>
      </header>

      <section class="summary-strip">
        <div><span>快照</span><strong>{{ run.snapshot_at || '—' }}</strong></div>
        <div><span>覆盖</span><strong>{{ coverageText }}</strong></div>
        <div><span>批次</span><strong>{{ run.workflow }}</strong></div>
        <div><span>请求</span><strong>见首页预算</strong></div>
      </section>

      <section class="metric-row">
        <div class="metric"><span>A1 元数据</span><strong>{{ run.metrics.a1 }}/{{ run.metrics.videos }}</strong></div>
        <div class="metric"><span>A2 信号</span><strong>{{ run.metrics.a2 }}/{{ run.metrics.videos }}</strong></div>
        <div class="metric"><span>A3 结构</span><strong>{{ run.metrics.a3 }}/{{ run.metrics.a3_total }}</strong><small v-if="run.metrics.a3_total === 0">暂无可判定结果</small></div>
        <div class="metric"><span>A4 证据</span><strong>{{ run.metrics.a4 }}/{{ run.metrics.videos }}</strong></div>
        <div class="metric"><span>A8 文稿</span><strong>{{ run.metrics.a8 }}/{{ run.metrics.videos }}</strong></div>
        <div class="metric hint"><span>A8-L</span><strong v-if="a8l?.applicable">{{ a8l.numerator }}/{{ a8l.denominator }}</strong><strong v-else>{{ a8l ? "不适用" : (run ? a8lLabel(run) : "—") }}</strong><small v-if="a8l?.applicable">{{ a8l.status }}</small></div>
      </section>

      <section class="section">
        <div class="section-head">
          <h2>视频列表 <span class="count">{{ videos.length }}</span></h2>
          <div class="filters">
            <input v-model="query" class="input" placeholder="搜索标题 / BV" />
            <select v-model="filter" class="input select">
              <option value="all">全部</option>
              <option value="awaiting">待分析</option>
              <option value="failed">有缺失</option>
              <option value="transcript">文稿未达标</option>
            </select>
          </div>
        </div>
        <div v-if="!filtered.length" class="state empty">没有匹配的视频</div>
        <div v-else class="table-wrap">
          <table class="video-table">
            <thead><tr><th>#</th><th>视频</th><th>播放</th><th>时长</th><th>文稿</th><th>分析</th><th>复核</th></tr></thead>
            <tbody>
              <tr v-for="row in filtered" :key="row.bvid">
                <td class="rank">{{ row.rank }}</td>
                <td>
                  <div class="video-cell">
                    <img v-if="row.cover_url" :src="row.cover_url" alt="" class="cover" />
                    <div v-else class="cover placeholder">无封面</div>
                    <div>
                      <RouterLink class="title-link" :to="`/runs/${runId}/videos/${row.bvid}`">{{ row.title }}</RouterLink>
                      <div class="sub"><code>{{ row.bvid }}</code><span v-if="row.author"> · {{ row.author }}</span></div>
                    </div>
                  </div>
                </td>
                <td>{{ fmtNumber(row.play) }}</td>
                <td>{{ fmtDuration(row.duration_s) }}</td>
                <td><span :class="['pill', row.transcript_state === 'ok' ? 'good' : 'warn']">{{ row.transcript_state === 'ok' ? row.transcript_chars + ' 字' : '未达标' }}</span></td>
                <td>
                  <span v-if="row.analysis_state === 'valid'" class="pill good">已通过</span>
                  <span v-else-if="row.analysis_state === 'invalid'" class="pill bad">校验失败</span>
                  <span v-else class="pill warn">待分析</span>
                </td>
                <td><span class="pill" :class="row.review_status === 'done' ? 'good' : row.review_status === 'stale' ? 'bad' : 'warn'">{{ reviewLabels[row.review_status] || '待复核' }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="section">
        <div class="section-head"><h2>阶段与执行</h2></div>
        <div class="stage-row">
          <div v-for="(stage, name) in run.stages" :key="name" class="stage">
            <span>{{ name }}</span>
            <strong>{{ stageStatus(stage) }}</strong>
          </div>
          <div v-if="!Object.keys(run.stages).length" class="muted">该旧运行没有阶段摘要，按产物展示。</div>
        </div>
      </section>
    </template>
  </div>
</template>
