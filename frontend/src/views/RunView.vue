<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { api, fmtDuration, fmtNumber, type RunSummary, type VideoRow } from '../api'
import type { A8L } from '../contracts'
import { METRIC_LABELS, STAGE_LABELS, formatDateTime, runSteps, workflowGuide } from '../ui'

const route = useRoute()
const run = ref<RunSummary | null>(null)
const videos = ref<VideoRow[]>([])
const a8l = ref<A8L | null>(null)
const reviewLabels: Record<string, string> = {
  pending: '待复核',
  language_done: '待质量',
  done: '已完成',
  stale: '已过期',
}
const loading = ref(true)
const error = ref('')
const filter = ref('all')
const query = ref('')

const runId = computed(() => String(route.params.runId))
const rankingRid = computed(() => Number((run.value?.query as Record<string, unknown>)?.rid))
const rankingScope = computed(() =>
  run.value?.mode === 'ranking'
    ? rankingRid.value === 0
      ? '全站排行榜'
      : `分区排行榜 rid=${Number.isFinite(rankingRid.value) ? rankingRid.value : '—'}`
    : '关键词研究',
)
const filtered = computed(() =>
  videos.value.filter((row) => {
    const okFilter =
      filter.value === 'all' ||
      (filter.value === 'awaiting' && !row.analysis) ||
      (filter.value === 'failed' && row.degraded.length) ||
      (filter.value === 'transcript' && row.transcript_state !== 'ok') ||
      (filter.value === 'review' && row.review_status !== 'done') ||
      (filter.value === 'invalid' && row.analysis_state === 'invalid')
    const q = query.value.trim().toLowerCase()
    return (
      okFilter && (!q || row.title.toLowerCase().includes(q) || row.bvid.toLowerCase().includes(q))
    )
  }),
)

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
      api<A8L>(`/api/runs/${target}/metrics/a8l`),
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
  const c = run.value?.coverage || {}
  if (run.value?.mode === 'keyword') {
    return `候选 ${c.candidate_count ?? '—'} 条，入选 ${c.selected_count ?? run.value?.counts.videos ?? '—'} 条${c.platform_truncated ? '（平台结果可能被截断）' : ''}`
  }
  return `返回 ${c.returned ?? '—'} 条，入选 ${c.selected_count ?? '—'} 条`
})
const guide = computed(() => (run.value ? workflowGuide(run.value) : null))
const steps = computed(() => (run.value ? runSteps(run.value) : []))
const metricItems = computed(() =>
  run.value
    ? [
        {
          key: 'a1',
          label: '基础信息',
          value: `${run.value.metrics.a1}/${run.value.metrics.videos}`,
        },
        {
          key: 'a2',
          label: '互动信号',
          value: `${run.value.metrics.a2}/${run.value.metrics.videos}`,
        },
        {
          key: 'a3',
          label: '内容结构',
          value: `${run.value.metrics.a3}/${run.value.metrics.a3_total}`,
        },
        {
          key: 'a4',
          label: '证据回查',
          value: `${run.value.metrics.a4}/${run.value.metrics.videos}`,
        },
        {
          key: 'a8',
          label: '可用文稿',
          value: `${run.value.metrics.a8}/${run.value.metrics.videos}`,
        },
        {
          key: 'a8l',
          label: '语言复核',
          value: a8l.value?.applicable
            ? `${a8l.value.numerator}/${a8l.value.denominator}`
            : '不适用',
        },
      ]
    : [],
)
</script>

<template>
  <div>
    <div class="crumbs">
      <RouterLink to="/">研究任务</RouterLink> / <span>{{ runId }}</span>
    </div>
    <div v-if="loading" class="state loading">正在读取运行摘要…</div>
    <div v-else-if="error" class="state error">
      <strong>无法打开运行</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="load">重试</button>
    </div>
    <template v-else-if="run">
      <header class="page-head">
        <div>
          <p class="eyebrow">
            {{ run.mode === 'ranking' ? rankingScope + ' 快照' : rankingScope }}
          </p>
          <h1>
            {{ run.mode === 'ranking' ? rankingScope : String(run.query.keyword || '关键词研究') }}
          </h1>
          <p class="muted mono">{{ run.run_id }}</p>
        </div>
        <div class="actions">
          <RouterLink v-if="guide" class="btn" :to="guide.nextTo">{{ guide.nextLabel }}</RouterLink>
          <RouterLink class="btn ghost" :to="`/runs/${runId}/reviews`">复核中心</RouterLink>
          <RouterLink class="btn ghost" :to="`/runs/${runId}/agent`">Agent 交接</RouterLink>
          <RouterLink
            v-if="run.report_valid && guide?.nextLabel !== '查看报告'"
            class="btn ghost"
            :to="`/runs/${runId}/report`"
            >查看报告</RouterLink
          >
          <button class="btn ghost" @click="load">刷新</button>
        </div>
      </header>

      <section v-if="guide" class="notice" :class="guide.tone === 'good' ? 'ok' : 'warn'">
        <strong>当前建议：{{ guide.nextLabel }}</strong>
        <span>{{ guide.desc }}</span>
      </section>

      <section class="workflow-steps" aria-label="研究进度">
        <div v-for="step in steps" :key="step.key" class="workflow-step" :class="step.state">
          <span class="step-dot">{{
            step.state === 'done' ? '✓' : step.state === 'current' ? '进行中' : '待开始'
          }}</span>
          <strong>{{ step.label }}</strong>
        </div>
      </section>

      <section class="summary-strip">
        <div>
          <span>快照时间</span><strong>{{ formatDateTime(run.snapshot_at) }}</strong>
        </div>
        <div>
          <span>数据覆盖</span><strong>{{ coverageText }}</strong>
        </div>
        <div>
          <span>当前阶段</span><strong>{{ guide?.label }}</strong>
        </div>
        <div>
          <span>下一步</span><strong>{{ guide?.nextLabel }}</strong>
        </div>
      </section>

      <section class="metric-row">
        <div
          v-for="item in metricItems"
          :key="item.key"
          class="metric"
          :title="METRIC_LABELS[item.key]?.help"
        >
          <span>{{ item.label }} <b class="help-dot">?</b></span>
          <strong>{{ item.value }}</strong>
        </div>
      </section>
      <p class="muted small">这些是质量检查项：数值表示该检查通过的视频数。悬停可查看含义。</p>

      <section class="section">
        <div class="section-head">
          <h2>
            视频列表 <span class="count">{{ videos.length }}</span>
          </h2>
          <div class="filters">
            <input
              v-model="query"
              aria-label="搜索标题或 BV 号"
              class="input"
              placeholder="搜索标题 / BV"
            />
            <select v-model="filter" aria-label="筛选视频" class="input select">
              <option value="all">全部</option>
              <option value="awaiting">待分析</option>
              <option value="failed">有缺失</option>
              <option value="transcript">文稿未达标</option>
              <option value="invalid">校验失败</option>
              <option value="review">待复核</option>
            </select>
          </div>
        </div>
        <div v-if="!filtered.length" class="state empty">没有匹配的视频</div>
        <div v-else class="table-wrap">
          <table class="video-table">
            <thead>
              <tr>
                <th>#</th>
                <th>视频</th>
                <th>播放</th>
                <th>时长</th>
                <th title="文稿是否足够支持证据核验">文稿</th>
                <th title="证据分析是否通过校验">分析</th>
                <th title="人工复核进度">复核</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in filtered" :key="row.bvid">
                <td class="rank">{{ row.rank }}</td>
                <td>
                  <div class="video-cell">
                    <img v-if="row.cover_url" :src="row.cover_url" alt="" class="cover" />
                    <div v-else class="cover placeholder">无封面</div>
                    <div>
                      <RouterLink class="title-link" :to="`/runs/${runId}/videos/${row.bvid}`">{{
                        row.title
                      }}</RouterLink>
                      <div class="sub">
                        <code>{{ row.bvid }}</code
                        ><span v-if="row.author"> · {{ row.author }}</span>
                      </div>
                    </div>
                  </div>
                </td>
                <td>{{ fmtNumber(row.play) }}</td>
                <td>{{ fmtDuration(row.duration_s) }}</td>
                <td>
                  <span :class="['pill', row.transcript_state === 'ok' ? 'good' : 'warn']">{{
                    row.transcript_state === 'ok' ? row.transcript_chars + ' 字' : '未达标'
                  }}</span>
                </td>
                <td>
                  <span v-if="row.analysis_state === 'valid'" class="pill good">已通过</span>
                  <span v-else-if="row.analysis_state === 'invalid'" class="pill bad"
                    >校验失败</span
                  >
                  <span v-else class="pill warn">待分析</span>
                </td>
                <td>
                  <span
                    class="pill"
                    :class="
                      row.review_status === 'done'
                        ? 'good'
                        : row.review_status === 'stale'
                          ? 'bad'
                          : 'warn'
                    "
                    >{{ reviewLabels[row.review_status] || '待复核' }}</span
                  >
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="section">
        <details class="details-panel">
          <summary>运行详情与技术信息</summary>
          <div class="stage-row">
            <div v-for="(stage, name) in run.stages" :key="name" class="stage">
              <span>{{ STAGE_LABELS[String(name)] || name }}</span>
              <strong>{{ stageStatus(stage) }}</strong>
            </div>
            <div v-if="!Object.keys(run.stages).length" class="muted">
              该旧运行没有阶段摘要，按产物展示。
            </div>
          </div>
          <p class="muted small">
            运行标识：<code>{{ run.run_id }}</code>
          </p>
        </details>
      </section>
    </template>
  </div>
</template>
