<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api, type VideoRow } from '../api'

const route = useRoute()
const runId = computed(() => String(route.params.runId))
const agent = ref<any>(null)
const videos = ref<VideoRow[]>([])
const exports = ref<Array<{ name: string; bytes: number }>>([])
const loading = ref(true)
const busy = ref('')
const error = ref('')
const message = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [status, list, files] = await Promise.all([
      api<any>(`/api/runs/${runId.value}/agent`),
      api<{ videos: VideoRow[] }>(`/api/runs/${runId.value}/videos`),
      api<{ exports: Array<{ name: string; bytes: number }> }>(`/api/runs/${runId.value}/exports`),
    ])
    agent.value = status
    videos.value = list.videos
    exports.value = files.exports
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    loading.value = false
  }
}

async function post(path: string, body: Record<string, unknown> = {}) {
  busy.value = path
  error.value = ''
  message.value = ''
  try {
    const result = await api<any>(`/api/runs/${runId.value}${path}`, {
      method: 'POST', body: JSON.stringify(body),
    })
    if (result.agent) agent.value = result.agent
    if (path.includes('report')) await load()
    message.value = path.includes('emit') ? '任务书已生成' : path.includes('collect') ? '收集校验完成' : '报告已生成'
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = ''
  }
}

async function curate(bvid: string, status: string) {
  busy.value = bvid
  try {
    await api(`/api/runs/${runId.value}/curation/${bvid}`, {
      method: 'PUT', body: JSON.stringify({ status }),
    })
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  } finally {
    busy.value = ''
  }
}

watch(() => route.params.runId, load, { immediate: true })
</script>

<template>
  <div>
    <div class="crumbs"><RouterLink to="/">研究任务</RouterLink> / <RouterLink :to="`/runs/${runId}`">运行</RouterLink> / <span>Agent 交接</span></div>
    <div v-if="loading" class="state loading">正在读取交接状态…</div>
    <div v-else-if="error && !agent" class="state error"><strong>无法读取</strong><p>{{ error }}</p><button class="btn" @click="load">重试</button></div>
    <template v-else>
      <header class="page-head">
        <div>
          <p class="eyebrow">W4 · Agent 交接</p>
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

      <section class="card">
        <div class="card-head"><h2>1. 生成任务书</h2><span class="pill">{{ agent.state }}</span></div>
        <p class="muted">任务书 {{ agent.jobs.count }} 份 · 返回 {{ agent.outputs.count }} 份 · 拒绝 {{ agent.rejected.count }} 份</p>
        <button class="btn" :disabled="!!busy" @click="post('/agent/emit-jobs')">
          {{ busy.includes('emit') ? '生成中…' : '生成任务书' }}
        </button>
        <p class="mono muted">{{ agent.jobs.directory }}</p>
      </section>

      <section class="card">
        <div class="card-head"><h2>2. 收集 Agent 输出</h2></div>
        <p v-if="agent.outputs.missing.length" class="muted">未返回：{{ agent.outputs.missing.join(', ') }}</p>
        <button class="btn" :disabled="!!busy || !agent.outputs.count" @click="post('/agent/collect')">
          {{ busy.includes('collect') ? '校验中…' : '收集校验' }}
        </button>
      </section>

      <section class="card" v-if="agent.rejected.count">
        <div class="card-head"><h2>拒绝记录</h2><span class="pill warn">{{ agent.rejected.count }}</span></div>
        <ul>
          <li v-for="item in agent.rejected.items" :key="item.bvid">
            <code>{{ item.bvid }}</code>
            <span>{{ (item.data.issues || []).map((i: any) => i.message).join('；') }}</span>
          </li>
        </ul>
      </section>

      <section class="card">
        <div class="card-head"><h2>3. 生成报告</h2></div>
        <button class="btn" :disabled="!!busy" @click="post('/report', { formats: ['md', 'csv', 'jsonl'] })">
          {{ busy.includes('report') ? '生成中…' : '生成报告' }}
        </button>
        <RouterLink class="btn ghost" :to="`/runs/${runId}/report`">打开报告</RouterLink>
        <ul>
          <li v-for="file in exports" :key="file.name">
            <a :href="`/api/runs/${runId}/exports/${file.name}`">{{ file.name }}</a>
          </li>
        </ul>
      </section>

      <section class="card">
        <div class="card-head"><h2>选题清单</h2><a :href="`/api/runs/${runId}/curation/export`">导出 CSV</a></div>
        <ul>
          <li v-for="video in videos" :key="video.bvid">
            <code>{{ video.bvid }}</code> {{ video.title }}
            <span v-if="agent.curation[video.bvid]" class="pill">{{ agent.curation[video.bvid].status }}</span>
            <button class="btn tiny" :disabled="!!busy" @click="curate(video.bvid, 'shortlisted')">采用</button>
            <button class="btn tiny ghost" :disabled="!!busy" @click="curate(video.bvid, 'hold')">暂存</button>
            <button class="btn tiny ghost" :disabled="!!busy" @click="curate(video.bvid, 'rejected')">弃用</button>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
