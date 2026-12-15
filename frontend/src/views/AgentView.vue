<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { api, type VideoRow } from '../api'
import type { AgentStatus } from '../contracts'

const route = useRoute()
const runId = computed(() => String(route.params.runId))
const agent = ref<AgentStatus | null>(null)
const videos = ref<VideoRow[]>([])
const exports = ref<Array<{ name: string; bytes: number }>>([])
const loading = ref(true)
const busy = ref('')
const error = ref('')
const message = ref('')
const notes = ref<Record<string, string>>({})
const noteRevisions = ref<Record<string, number>>({})
const noteDirty = ref<Record<string, boolean>>({})
const labels: Record<string, string> = {
  jobs_missing: '待生成任务书',
  awaiting_agent: '等待 Agent 返回',
  partial_return: '部分返回',
  collect_ready: '可收集',
  collected: '已收集',
  partial_rejected: '部分拒收',
  failed: '失败',
}
const curationLabels: Record<string, string> = {
  shortlisted: '采用',
  hold: '暂存',
  rejected: '弃用',
}
const jobText = ref('')
const jobBvid = ref('')
const stateLabel = computed(
  () => labels[String(agent.value?.state || '')] || String(agent.value?.state || ''),
)
const nextStep = computed(() => {
  const state = String(agent.value?.state || '')
  if (!agent.value) return ''
  if (state === 'jobs_missing') return '先生成任务书，再交给 Agent 分析。'
  if (state === 'awaiting_agent') return '把任务书交给 Agent，等待返回文件；返回后点“收集校验”。'
  if (state === 'partial_return')
    return `已返回 ${agent.value.outputs.count}/${agent.value.jobs.count} 份，继续等待剩余任务书返回。`
  if (state === 'collect_ready') return '返回文件已就绪，点击“收集校验”检查并入库。'
  if (state === 'partial_rejected') return '有视频未通过校验。修复对应返回文件后重新收集。'
  if (state === 'collected') return '分析已通过，下一步生成报告并整理选题。'
  if (state === 'failed') return '上次收集没有成功，请检查重新收集。'
  return ''
})
const flowSteps = computed(() => [
  {
    label: '准备任务书',
    done: (agent.value?.jobs?.count ?? 0) > 0,
    current: agent.value?.state === 'jobs_missing',
  },
  {
    label: '等待返回',
    done:
      agent.value?.state &&
      !['jobs_missing', 'awaiting_agent', 'partial_return'].includes(agent.value.state),
    current: ['awaiting_agent', 'partial_return'].includes(agent.value?.state ?? ''),
  },
  {
    label: '收集校验',
    done: ['collected'].includes(agent.value?.state ?? ''),
    current: ['collect_ready', 'partial_rejected', 'failed'].includes(agent.value?.state ?? ''),
  },
  {
    label: '报告与选题',
    done: exports.value.length > 0 && agent.value?.state === 'collected',
    current: agent.value?.state === 'collected',
  },
])
const exportInfo: Record<string, string> = {
  'report.md': '完整研究结论与证据说明，适合阅读和分享。',
  'summary.csv': '每条视频的评分、证据数量和复核标记，适合筛选排序。',
  'analysis.jsonl': '结构化分析结果，供程序或进一步分析使用。',
  'acceptance.csv': '逐条验收信息，检查数据完整性和校验状态。',
}
let timer: ReturnType<typeof setInterval> | undefined

async function load(silent = false) {
  if (!silent) loading.value = true
  error.value = ''
  try {
    const [status, list, files] = await Promise.all([
      api<AgentStatus>(`/api/runs/${runId.value}/agent`),
      api<{ videos: VideoRow[] }>(`/api/runs/${runId.value}/videos`),
      api<{ exports: Array<{ name: string; bytes: number }> }>(`/api/runs/${runId.value}/exports`),
    ])
    agent.value = status
    videos.value = list.videos
    exports.value = files.exports
    for (const video of videos.value) {
      const record = agent.value.curation?.[video.bvid]
      if (!noteDirty.value[video.bvid]) {
        notes.value[video.bvid] = String(record?.note || '')
        noteRevisions.value[video.bvid] = Number(record?.revision || 0)
      }
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (!silent) loading.value = false
  }
}

async function post(path: string, body: Record<string, unknown> = {}) {
  if (path.includes('emit') && agent.value?.jobs?.count) {
    if (!window.confirm('重新生成任务书会替换当前任务书，是否继续？')) return
  }
  busy.value = path
  error.value = ''
  message.value = ''
  try {
    const result = await api<{ agent?: AgentStatus }>(`/api/runs/${runId.value}${path}`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
    if (result.agent) agent.value = result.agent
    if (path.includes('report') || path.includes('collect') || path.includes('emit')) await load()
    message.value = path.includes('emit')
      ? '任务书已生成'
      : path.includes('collect')
        ? '收集校验完成'
        : '报告已生成'
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = ''
  }
}

async function curate(bvid: string, status: string, withNote = false) {
  busy.value = bvid
  try {
    const body: Record<string, string> = { status }
    if (withNote) body.note = notes.value[bvid] ?? ''
    const headers: Record<string, string> = {}
    // 状态与备注共享草稿版本；只有服务端接受该版本后才推进。
    const revision = noteRevisions.value[bvid] ?? 0
    headers['If-Match'] = String(revision)
    const result = await api<{ record: { revision: number } }>(
      `/api/runs/${runId.value}/curation/${bvid}`,
      {
        method: 'PUT',
        body: JSON.stringify(body),
        headers,
      },
    )
    if (result?.record?.revision !== undefined) {
      noteRevisions.value[bvid] = Number(result.record.revision)
    }
    if (withNote) noteDirty.value[bvid] = false
    await load(true)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = ''
  }
}

function markDirty(bvid: string) {
  noteDirty.value[bvid] = true
  if (noteRevisions.value[bvid] === undefined) {
    noteRevisions.value[bvid] = Number(agent.value?.curation?.[bvid]?.revision || 0)
  }
}

async function openJob(bvid: string) {
  jobBvid.value = bvid
  try {
    jobText.value = (
      await api<{ text: string }>(`/api/runs/${runId.value}/agent/jobs/${bvid}`)
    ).text
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  }
}

watch(
  () => route.params.runId,
  () => {
    void load()
    if (timer) clearInterval(timer)
    timer = setInterval(() => {
      void load(true)
    }, 3000)
  },
  { immediate: true },
)
onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div>
    <div class="crumbs">
      <RouterLink to="/">研究任务</RouterLink> /
      <RouterLink :to="`/runs/${runId}`">运行</RouterLink> / <span>Agent 交接</span>
    </div>
    <div v-if="loading" class="state loading">正在读取交接状态…</div>
    <div v-else-if="error && !agent" class="state error">
      <strong>无法读取</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="load()">重试</button>
    </div>
    <template v-else-if="agent">
      <header class="page-head">
        <div>
          <p class="eyebrow">Agent 协作</p>
          <h1>任务书、收集与报告</h1>
          <p class="muted mono">{{ runId }}</p>
        </div>
        <div class="actions">
          <RouterLink class="btn ghost" :to="`/runs/${runId}`">返回运行</RouterLink>
          <RouterLink class="btn ghost" :to="`/runs/${runId}/report`">报告</RouterLink>
        </div>
      </header>
      <p v-if="error" class="state error">{{ error }}</p>
      <p v-if="message" class="state ok">{{ message }}</p>
      <section v-if="nextStep" class="notice ok"><strong>下一步</strong>{{ nextStep }}</section>
      <section class="workflow-steps" aria-label="Agent 交接进度">
        <div
          v-for="(step, index) in flowSteps"
          :key="step.label"
          class="workflow-step"
          :class="step.done ? 'done' : step.current ? 'current' : ''"
        >
          <span class="step-dot">{{ step.done ? '✓' : index + 1 }}</span>
          <strong>{{ step.label }}</strong>
        </div>
      </section>

      <section class="card">
        <div class="card-head">
          <h2>1. 生成任务书</h2>
          <span class="pill">{{ stateLabel }}</span>
        </div>
        <p class="step-desc">
          为每条待分析视频生成一份任务书。把它交给 Agent
          或外部模型，返回结果写入“返回目录”后回来校验。
        </p>
        <p class="muted">
          任务书 {{ agent.jobs.count }} 份 · 返回 {{ agent.outputs.count }} 份 · 榜内拒收
          {{ agent.rejected.count }} 份 · 榜外异常 {{ agent.foreign_rejected?.count ?? 0 }} 条 ·
          通过 {{ agent.summary?.accepted ?? agent.analysis_count }} 份 · 素材不足
          {{ agent.summary?.insufficient ?? 0 }} 份 · 引文失败
          {{ agent.summary?.failed_claims ?? 0 }} 条
        </p>
        <button class="btn" :disabled="!!busy" @click="post('/agent/emit-jobs')">
          {{ busy.includes('emit') ? '生成中…' : '生成任务书' }}
        </button>
        <details class="details-panel">
          <summary>查看任务书目录</summary>
          <p class="mono muted">{{ agent.jobs.directory }}</p>
        </details>
        <ul>
          <li v-for="job in agent.jobs.items" :key="job.bvid">
            <code>{{ job.bvid }}</code> · E {{ job.evidence }} · {{ job.chars }} 字符
            <button class="btn tiny ghost" @click="openJob(job.bvid)">查看</button>
          </li>
        </ul>
        <details v-if="jobText">
          <summary>{{ jobBvid }} 任务书</summary>
          <pre>{{ jobText }}</pre>
        </details>
        <div v-if="agent.q13_skipped?.length" class="state warn">
          Q13 跳过 {{ agent.q13_skipped.length }} 条：
          <span v-for="item in agent.q13_skipped" :key="item.bvid"
            >{{ item.bvid }}（{{ item.reason }}）</span
          >
        </div>
      </section>

      <section class="card">
        <div class="card-head"><h2>2. 收集 Agent 输出</h2></div>
        <p class="step-desc">
          返回文件会经过结构、证据和引文校验。通过的结果入库，失败或材料不足会单独列出。
        </p>
        <p v-if="agent.outputs.missing.length" class="muted">
          未返回：{{ agent.outputs.missing.join(', ') }}
        </p>
        <button
          class="btn"
          :disabled="!!busy || !agent.outputs.count"
          @click="post('/agent/collect')"
        >
          {{ busy.includes('collect') ? '校验中…' : '收集校验' }}
        </button>
      </section>

      <section v-if="agent.rejected.count" class="card">
        <div class="card-head">
          <h2>拒绝记录</h2>
          <span class="pill warn">{{ agent.rejected.count }}</span>
        </div>
        <ul>
          <li v-for="item in agent.rejected.items" :key="item.bvid">
            <code>{{ item.bvid }}</code>
            <span>{{ (item.data.issues || []).map((i) => i.message).join('；') }}</span>
            <details>
              <summary>查看拒收 JSON</summary>
              <pre>{{ JSON.stringify(item.data, null, 2) }}</pre>
            </details>
          </li>
        </ul>
      </section>

      <section class="card">
        <div class="card-head"><h2>3. 生成报告</h2></div>
        <p class="step-desc">
          生成后可预览完整报告，并下载分析结果。单独刷新一种格式不会影响其他仍有效的文件。
        </p>
        <button
          class="btn"
          :disabled="!!busy"
          @click="post('/report', { formats: ['md', 'csv', 'jsonl'] })"
        >
          {{ busy.includes('report') ? '生成中…' : '生成报告' }}
        </button>
        <RouterLink class="btn ghost" :to="`/runs/${runId}/report`">打开报告</RouterLink>
        <ul v-if="exports.length" class="export-list">
          <li v-for="file in exports" :key="file.name">
            <span>
              <a :href="`/api/runs/${runId}/exports/${file.name}`">{{ file.name }}</a>
              <small>{{ exportInfo[file.name] || '当前批次可下载文件' }}</small>
            </span>
          </li>
        </ul>
        <p v-else class="muted small">当前还没有可下载文件，请先生成报告。</p>
      </section>

      <section class="card">
        <div class="card-head">
          <h2>选题清单</h2>
          <a :href="`/api/runs/${runId}/curation/export`">导出 CSV</a>
        </div>
        <p class="step-desc">
          把值得继续做的视频标为“采用”，暂时保留标为“暂存”，不采用标为“弃用”；备注会和清单一起导出。
        </p>
        <div class="curation-summary">
          <span
            >采用
            {{
              Object.values(agent.curation || {}).filter((x) => x.status === 'shortlisted').length
            }}</span
          >
          <span
            >暂存
            {{
              Object.values(agent.curation || {}).filter((x) => x.status === 'hold').length
            }}</span
          >
          <span
            >弃用
            {{
              Object.values(agent.curation || {}).filter((x) => x.status === 'rejected').length
            }}</span
          >
        </div>
        <ul>
          <li v-for="video in videos" :key="video.bvid">
            <code>{{ video.bvid }}</code> {{ video.title }}
            <span v-if="agent.curation[video.bvid]" class="pill">{{
              curationLabels[agent.curation[video.bvid].status] || agent.curation[video.bvid].status
            }}</span>
            <input
              v-model="notes[video.bvid]"
              :aria-label="video.title + ' 选题备注'"
              placeholder="选题备注"
              @input="markDirty(video.bvid)"
            />
            <button class="btn tiny" :disabled="!!busy" @click="curate(video.bvid, 'shortlisted')">
              采用
            </button>
            <button class="btn tiny ghost" :disabled="!!busy" @click="curate(video.bvid, 'hold')">
              暂存
            </button>
            <button
              class="btn tiny ghost"
              :disabled="!!busy"
              @click="curate(video.bvid, 'rejected')"
            >
              弃用
            </button>
            <button
              class="btn tiny ghost"
              :disabled="!!busy"
              @click="curate(video.bvid, agent.curation[video.bvid]?.status || 'hold', true)"
            >
              保存备注
            </button>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
