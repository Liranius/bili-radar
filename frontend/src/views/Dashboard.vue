<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'

import { api, type RunSummary, type TaskSummary } from '../api'
import { formatDateTime, runTitle, statusToneClass, workflowGuide } from '../ui'

defineOptions({ name: 'ResearchDashboard' })
type Response = {
  runs: RunSummary[]
  budget: {
    used: number
    daily_limit: number
    remaining: number
    stopped: boolean
    stop_reason: string | null
  }
}
type TaskResponse = { task: TaskSummary; run_id?: string }
const data = ref<Response | null>(null)
const error = ref('')
const loading = ref(true)
const creating = ref(false)
const formError = ref('')
const task = ref<TaskSummary | null>(null)
const tasks = ref<TaskSummary[]>([])
let source: EventSource | null = null
let idempotencyKey = ''
const form = reactive({ mode: 'keyword', keyword: '', days: 30, limit: 10, rid: 0 })
const active = computed(
  () => task.value && ['queued', 'running', 'canceling'].includes(task.value.status),
)
const taskResult = computed(() => task.value?.result)
const reportCount = computed(() =>
  data.value ? data.value.runs.filter((r) => r.has_report && r.report_valid).length : 0,
)
const pendingCount = computed(() =>
  data.value ? data.value.runs.reduce((n, r) => n + Number(r.counts.pending || 0), 0) : 0,
)
const taskStatusLabel: Record<string, string> = {
  queued: '排队中',
  running: '进行中',
  canceling: '取消中',
  canceled: '已取消',
  succeeded: '已完成',
  failed: '失败',
  interrupted: '已中断',
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api<Response>('/api/runs')
    tasks.value = (await api<{ tasks: TaskSummary[] }>('/api/tasks')).tasks
    const saved = localStorage.getItem('bili-radar-last-task')
    if (saved && !task.value) await watchTask(saved)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

function closeSource() {
  source?.close()
  source = null
}

async function watchTask(taskId: string) {
  closeSource()
  try {
    task.value = await api<TaskSummary>(`/api/tasks/${taskId}`)
  } catch {
    localStorage.removeItem('bili-radar-last-task')
    return
  }
  localStorage.setItem('bili-radar-last-task', taskId)
  if (!['queued', 'running', 'canceling'].includes(task.value.status)) return
  source = new EventSource(`/api/tasks/${taskId}/events`)
  const apply = (payload: Partial<TaskSummary>) => {
    if (!task.value) return
    if (payload.status === 'running' && ['canceling', 'canceled'].includes(task.value.status))
      return
    task.value = { ...task.value, ...payload }
  }
  for (const name of ['progress', 'canceling', 'succeeded', 'failed', 'canceled', 'end']) {
    source.addEventListener(name, (event) => {
      try {
        apply(JSON.parse(event.data))
      } catch {
        /* ignore malformed */
      }
      if (['succeeded', 'failed', 'canceled', 'end'].includes(name)) {
        closeSource()
        void load()
      }
    })
  }
}

async function createTask() {
  if (creating.value) return
  formError.value = ''
  if (form.mode === 'keyword' && !form.keyword.trim()) {
    formError.value = '请输入关键词'
    return
  }
  if (!idempotencyKey) idempotencyKey = crypto.randomUUID()
  creating.value = true
  try {
    const payload =
      form.mode === 'keyword'
        ? { mode: 'keyword', keyword: form.keyword.trim(), days: form.days, limit: form.limit }
        : { mode: 'ranking', rid: form.rid, limit: form.limit }
    const result = await api<TaskResponse>('/api/runs', {
      method: 'POST',
      headers: { 'Idempotency-Key': idempotencyKey },
      body: JSON.stringify(payload),
    })
    idempotencyKey = ''
    await watchTask(result.task.task_id)
    await load()
  } catch (e) {
    formError.value = e instanceof Error ? e.message : String(e)
  } finally {
    creating.value = false
  }
}

async function cancelTask() {
  if (!task.value || task.value.status === 'canceling') return
  if (!confirm('取消任务？当前阶段结束后停止，已产生的部分产物会保留。')) return
  try {
    const updated = await api<TaskSummary>(`/api/tasks/${task.value.task_id}/cancel`, {
      method: 'POST',
    })
    await watchTask(updated.task_id)
    if (updated.status !== 'canceling') {
      closeSource()
      await load()
    }
  } catch (e) {
    formError.value = e instanceof Error ? e.message : String(e)
  }
}

async function resumeTask() {
  if (!task.value) return
  try {
    const result = await api<{ task: TaskSummary }>(`/api/tasks/${task.value.task_id}/resume`, {
      method: 'POST',
    })
    await watchTask(result.task.task_id)
  } catch (e) {
    formError.value = e instanceof Error ? e.message : String(e)
  }
}

const phaseLabel: Record<string, string> = {
  queued: '排队',
  discover: '发现',
  fetch: '采集',
  transcribe: '转写',
  done: '完成',
  blocked: '预算/拦截',
  failed: '失败',
  canceling: '取消中',
  canceled: '已取消',
  interrupted: '已中断',
}

function modeLabel(run: RunSummary) {
  if (run.mode !== 'ranking') return '关键词'
  const rid = Number((run.query as Record<string, unknown>).rid)
  return rid === 0 ? '全站排行榜' : `分区排行榜 rid=${Number.isFinite(rid) ? rid : '—'}`
}
onMounted(load)
onUnmounted(closeSource)
</script>

<template>
  <div>
    <header class="page-head">
      <div>
        <p class="eyebrow">研究工作台</p>
        <h1>从选题到报告</h1>
        <p class="muted">创建研究，跟踪进度，继续未完成的分析与复核。</p>
      </div>
      <button class="btn ghost" @click="load">刷新</button>
    </header>

    <section v-if="data" class="panel create-panel">
      <div class="panel-head">
        <h2>开始一次新研究</h2>
        <span class="muted">今日请求 {{ data.budget.used }}/{{ data.budget.daily_limit }}</span>
      </div>
      <p class="muted small">
        选一个主题或榜单，系统会后台发现候选、采集数据并生成文稿。每次最多 10 条视频。
      </p>
      <div class="create-row">
        <div class="choice-row">
          <button
            class="choice"
            :class="{ selected: form.mode === 'keyword' }"
            @click="form.mode = 'keyword'"
          >
            关键词
          </button>
          <button
            class="choice"
            :class="{ selected: form.mode === 'ranking' }"
            @click="form.mode = 'ranking'"
          >
            排行榜
          </button>
        </div>
        <input
          v-if="form.mode === 'keyword'"
          v-model="form.keyword"
          aria-label="研究关键词"
          class="input"
          placeholder="例如：AI 编程"
          @keyup.enter="createTask"
        />
        <select v-else v-model.number="form.rid" aria-label="排行榜分区" class="input">
          <option :value="0">全站排行榜</option>
          <option :value="1">动画</option>
          <option :value="36">科技</option>
        </select>
        <label v-if="form.mode === 'keyword'" class="small-label"
          >天数 <input v-model.number="form.days" type="number" min="1" max="365" class="mini"
        /></label>
        <label class="small-label"
          >条数 <input v-model.number="form.limit" type="number" min="1" max="10" class="mini"
        /></label>
        <button class="btn" :disabled="creating" @click="createTask">
          {{ creating ? '创建中…' : '开始研究' }}
        </button>
      </div>
      <p v-if="formError" role="alert" class="notice error">{{ formError }}</p>
      <p v-if="data.budget.stopped" class="notice error">
        预算/平台拦截：{{ data.budget.stop_reason }}
      </p>
    </section>

    <section v-if="task" class="panel task-panel">
      <div class="panel-head">
        <h2>当前任务</h2>
        <span
          class="pill"
          :class="
            task.status === 'succeeded'
              ? 'good'
              : ['failed', 'canceled'].includes(task.status)
                ? 'bad'
                : 'warn'
          "
          >{{ taskStatusLabel[task.status] || task.status }}</span
        >
      </div>
      <p class="mono small">{{ task.task_id }} · {{ task.run_id }}</p>
      <div class="progress-track">
        <div
          class="progress-bar"
          :style="{ width: `${Math.round((task.progress || 0) * 100)}%` }"
        ></div>
      </div>
      <p class="muted">
        {{ phaseLabel[task.phase] || task.phase }} · {{ Math.round((task.progress || 0) * 100) }}%
        <span v-if="task.status === 'canceling'"> · 正在等待当前阶段结束…</span>
        <span v-if="task.error"> · {{ task.error }}</span>
      </p>
      <p
        v-if="taskResult && (taskResult.selected !== undefined || taskResult.status)"
        class="muted small"
      >
        <span v-if="taskResult.status">结果 {{ taskResult.status }}</span>
        <span v-if="taskResult.selected !== undefined"> · 入选 {{ taskResult.selected }}</span>
        <span v-if="taskResult.fetch">
          · 采集 {{ taskResult.fetch.count }}（成功
          {{ taskResult.fetch.material_count || 0 }}）</span
        >
        <span v-if="taskResult.transcribe">
          · 文稿达标 {{ taskResult.transcribe.usable || 0 }}</span
        >
        <span v-if="taskResult.requests !== undefined"> · 请求 {{ taskResult.requests }}</span>
        <span v-if="taskResult.degraded?.length"> · 降级 {{ taskResult.degraded.join(',') }}</span>
      </p>
      <div class="row-actions">
        <button
          v-if="active"
          class="btn ghost"
          :disabled="task.status === 'canceling'"
          @click="cancelTask"
        >
          {{ task.status === 'canceling' ? '取消中…' : '取消' }}
        </button>
        <button
          v-if="['failed', 'canceled', 'interrupted'].includes(task.status)"
          class="btn"
          @click="resumeTask"
        >
          恢复
        </button>
        <RouterLink v-if="task.status === 'succeeded'" class="btn" :to="`/runs/${task.run_id}`"
          >打开运行</RouterLink
        >
      </div>
    </section>

    <div v-if="loading" class="grid cards">
      <div v-for="i in 4" :key="i" class="card skeleton"></div>
    </div>
    <div v-else-if="error" class="state error">
      <strong>无法加载运行列表</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="load">重试</button>
    </div>
    <template v-else-if="data">
      <section class="stats">
        <div class="stat">
          <span>研究运行</span><strong>{{ data.runs.length }}</strong
          ><small>历史研究</small>
        </div>
        <div class="stat">
          <span>今日请求</span
          ><strong
            >{{ data.budget.used }}<em>/{{ data.budget.daily_limit }}</em></strong
          ><small>{{
            data.budget.stopped
              ? '已停止：' + data.budget.stop_reason
              : '剩余 ' + data.budget.remaining
          }}</small>
        </div>
        <div class="stat">
          <span>待处理分析</span><strong>{{ pendingCount }}</strong
          ><small>等待 Agent 或校验</small>
        </div>
        <div class="stat">
          <span>有效报告</span><strong>{{ reportCount }}</strong
          ><small>可直接查看</small>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <h2>最近研究</h2>
          <span class="muted">{{ data.runs.length }} 个运行</span>
        </div>
        <div v-if="!data.runs.length" class="state empty">
          <strong>还没有研究运行</strong>
          <p>使用上方表单创建第一个关键词或排行榜研究。</p>
        </div>
        <div v-else class="run-list">
          <article v-for="run in data.runs" :key="run.run_id" class="run-card">
            <div class="run-main">
              <div class="run-title-row">
                <span class="badge">{{ modeLabel(run) }}</span>
                <span class="pill" :class="statusToneClass(workflowGuide(run).tone)">{{
                  workflowGuide(run).label
                }}</span>
                <code class="run-id">{{ run.run_id }}</code>
              </div>
              <h3>{{ runTitle(run) }}</h3>
              <p class="muted">{{ workflowGuide(run).desc }}</p>
              <div class="chips">
                <span>视频 {{ run.counts.videos }}</span>
                <span>已分析 {{ run.counts.accepted }}/{{ run.counts.videos }}</span>
                <span>{{ formatDateTime(run.snapshot_at || run.created_at) }}</span>
                <span v-if="run.coverage.platform_truncated">平台结果可能被截断</span>
              </div>
            </div>
            <div class="run-actions">
              <RouterLink class="btn" :to="workflowGuide(run).nextTo">{{
                workflowGuide(run).nextLabel
              }}</RouterLink>
              <RouterLink class="btn ghost" :to="`/runs/${run.run_id}`">查看运行</RouterLink>
            </div>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>
