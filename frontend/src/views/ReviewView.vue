<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, type RunSummary } from '../api'

const route = useRoute()
const router = useRouter()
const runId = computed(() => String(route.params.runId))
const selectedBvid = computed(() => String(route.params.bvid || ''))
const run = ref<RunSummary | null>(null)
const reviewData = ref<any>(null)
const a8l = ref<any>(null)
const detail = ref<any>(null)
const loading = ref(true)
const detailLoading = ref(false)
const error = ref('')
const saveError = ref('')
const saving = ref(false)
const message = ref('')
const audio = ref<HTMLAudioElement | null>(null)
const currentTime = ref(0)
const activeTab = ref<'language' | 'quality'>('language')
const form = ref({
  classification: 'U', basis: '', page: 1, windows: [] as any[], spanStart: 0, spanEnd: 0,
  status: 'pending', corrections: [] as any[],
})
let seq = 0

const rows = computed(() => reviewData.value?.reviews || [])
const currentRow = computed(() => rows.value.find((row: any) => row.bvid === selectedBvid.value))
const language = computed(() => currentRow.value?.language || null)
const quality = computed(() => currentRow.value?.quality || null)
const segments = computed(() => detail.value?.transcript?.segments || [])
const audioPages = computed(() => detail.value?.audio?.pages || [])
const audioUrl = computed(() => audioPages.value[0]?.url || '')
const classificationLabel: Record<string, string> = { L: '语言为主', M: '语言+非语言', N: '非语言', U: '待确认' }
const statusLabel: Record<string, string> = {
  unreviewed: '未开始', in_progress: '分类中', pass: '达标', fail: '未达标',
  sample_insufficient: '样本不足', no_language_samples: '无语言样本',
  stale: '复核过期', not_applicable: '不适用',
}

async function loadRun() {
  const current = ++seq
  loading.value = true
  error.value = ''
  try {
    const [r, reviews] = await Promise.all([
      api<RunSummary>(`/api/runs/${runId.value}`),
      api<any>(`/api/runs/${runId.value}/reviews`),
    ])
    if (current !== seq) return
    run.value = r
    reviewData.value = reviews
    a8l.value = reviews.a8l
    if (reviews.reviews?.length && !selectedBvid.value) {
      router.replace(`/runs/${runId.value}/reviews/${reviews.reviews[0].bvid}`)
    }
  } catch (e) {
    if (current === seq) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (current === seq) loading.value = false
  }
}

async function loadDetail() {
  if (!selectedBvid.value) return
  detailLoading.value = true
  saveError.value = ''
  message.value = ''
  detail.value = null
  try {
    detail.value = await api<any>(`/api/runs/${runId.value}/videos/${selectedBvid.value}`)
    const row = currentRow.value
    const lang = row?.language
    const qual = row?.quality
    const duration = Number(detail.value?.video?.duration_s || 0)
    activeTab.value = lang?.classification === 'L' || lang?.classification === 'M' ? 'language' : 'language'
    form.value = {
      classification: lang?.classification || 'U',
      basis: lang?.basis || '',
      page: Number(lang?.page || 1),
      windows: lang?.windows?.length ? JSON.parse(JSON.stringify(lang.windows)) : defaultWindows(duration),
      spanStart: Number(lang?.language_span?.[0] ?? 0),
      spanEnd: Number(lang?.language_span?.[1] ?? Math.round(duration)),
      status: qual?.status || 'pending',
      corrections: qual?.corrections?.length ? JSON.parse(JSON.stringify(qual.corrections)) : [],
    }
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : String(e)
  } finally {
    detailLoading.value = false
  }
}

function defaultWindows(duration: number) {
  const total = Math.max(1, duration || 1)
  return [
    { label: '开头', start_s: 0, end_s: Math.min(30, total) },
    { label: '中段', start_s: Number((total * 0.4).toFixed(2)), end_s: Number((total * 0.6).toFixed(2)) },
    { label: '结尾', start_s: Number(Math.max(0, total - 30).toFixed(2)), end_s: total },
  ]
}

async function reloadAll() {
  await loadRun()
  await loadDetail()
}

async function saveLanguage() {
  if (!selectedBvid.value) return
  saving.value = true
  saveError.value = ''
  message.value = ''
  try {
    const revision = Number(currentRow.value?.language?.revision || 0)
    const payload: any = {
      classification: form.value.classification,
      basis: form.value.basis,
      page: form.value.page,
      windows: form.value.windows,
      language_span: ['L', 'M'].includes(form.value.classification)
        ? [Number(form.value.spanStart), Number(form.value.spanEnd)] : null,
    }
    await api<any>(`/api/runs/${runId.value}/reviews/language/${selectedBvid.value}`, {
      method: 'PUT',
      headers: { 'If-Match': String(revision) },
      body: JSON.stringify(payload),
    })
    await reloadAll()
    message.value = '语言分类已保存' 
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}

async function saveQuality() {
  if (!selectedBvid.value) return
  saving.value = true
  saveError.value = ''
  message.value = ''
  try {
    const revision = Number(currentRow.value?.quality?.revision || 0)
    const payload = {
      classification: form.value.classification,
      status: form.value.status,
      page: form.value.page,
      corrections: form.value.corrections.filter((item: any) => item.corrected || item.asr),
    }
    await api<any>(`/api/runs/${runId.value}/reviews/transcript/${selectedBvid.value}`, {
      method: 'PUT',
      headers: { 'If-Match': String(revision) },
      body: JSON.stringify(payload),
    })
    await reloadAll()
    message.value = '质量复核已保存' 
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}

async function importM4() {
  saving.value = true
  saveError.value = ''
  message.value = ''
  try {
    const result = await api<any>(`/api/runs/${runId.value}/reviews/import`, { method: 'POST' })
    await reloadAll()
    message.value = `已导入 ${result.imported.language} 条分类、${result.imported.quality} 条质量复核`
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}

function seek(start: number) {
  if (!audio.value) return
  audio.value.currentTime = Math.max(0, start)
  audio.value.play().catch(() => undefined)
}

function onTime() {
  if (audio.value) currentTime.value = audio.value.currentTime
}

function isActive(segment: any) {
  return currentTime.value >= Number(segment.start) && currentTime.value < Number(segment.end)
}

function choose(name: string) {
  activeTab.value = name as 'language' | 'quality'
}

watch(() => [route.params.runId, route.params.bvid], async () => {
  if (!reviewData.value || reviewData.value.run_id !== route.params.runId) await loadRun()
  await nextTick()
  await loadDetail()
}, { immediate: true })
</script>

<template>
  <div>
    <div class="crumbs">
      <RouterLink to="/">研究任务</RouterLink> /
      <RouterLink :to="`/runs/${runId}`">运行</RouterLink> /
      <span>人工复核</span>
    </div>
    <div v-if="loading" class="state loading">正在读取复核数据…</div>
    <div v-else-if="error" class="state error"><strong>无法打开复核中心</strong><p>{{ error }}</p><button class="btn" @click="reloadAll">重试</button></div>
    <template v-else-if="run">
      <header class="page-head">
        <div>
          <p class="eyebrow">{{ run.mode === 'ranking' ? '全站排行榜' : '关键词运行' }} · 人工复核</p>
          <h1>复核中心</h1>
          <p class="muted mono">{{ runId }}</p>
        </div>
        <div class="row-actions">
          <button class="btn ghost" :disabled="saving" @click="importM4">导入 M4 归档</button>
          <button class="btn ghost" @click="reloadAll">刷新</button>
        </div>
      </header>

      <section class="a8l-summary">
        <div class="a8l-main">
          <span class="eyebrow">A8-L 语言型样本</span>
          <strong>{{ a8l?.numerator ?? '—' }}/{{ a8l?.denominator ?? '—' }}</strong>
          <span class="pill" :class="a8l?.status === 'pass' ? 'good' : a8l?.status === 'not_applicable' ? 'warn' : 'bad'">
            {{ statusLabel[a8l?.status] || a8l?.status || '—' }}
          </span>
        </div>
        <div class="a8l-counts">
          <span>L {{ a8l?.counts?.L ?? '—' }}</span><span>M {{ a8l?.counts?.M ?? '—' }}</span>
          <span>N {{ a8l?.counts?.N ?? '—' }}</span><span>U {{ a8l?.counts?.U ?? '—' }}</span>
          <span v-if="a8l?.ratio !== undefined">比例 {{ Math.round((a8l.ratio || 0) * 100) }}% · 门槛 {{ Math.round((a8l.target || 0.7) * 100) }}%</span>
        </div>
        <p v-if="a8l?.reasons?.length" class="muted small">{{ a8l.reasons.join('；') }}</p>
      </section>

      <div class="review-layout">
        <section class="panel review-list-panel">
          <div class="panel-head"><h2>待复核视频</h2><span class="muted">{{ rows.length }} 条</span></div>
          <div class="review-rows">
            <RouterLink v-for="row in rows" :key="row.bvid" :to="`/runs/${runId}/reviews/${row.bvid}`"
                        class="review-row" :class="{ selected: row.bvid === selectedBvid }">
              <span class="rank">#{{ row.rank }}</span>
              <span class="review-row-main"><strong>{{ row.title }}</strong><small>{{ row.bvid }}</small></span>
              <span class="pill" :class="row.language?.classification === 'L' || row.language?.classification === 'M' ? 'good' : row.language?.classification ? 'warn' : ''">
                {{ row.language?.classification || '未分类' }}
              </span>
              <span class="pill" :class="row.quality?.status === 'pass' ? 'good' : row.quality?.status === 'fail' ? 'bad' : 'warn'">
                {{ row.quality?.status || '—' }}
              </span>
              <span v-if="row.language_stale || row.quality_stale" class="pill bad">stale</span>
            </RouterLink>
          </div>
        </section>

        <section v-if="detail" class="panel review-editor">
          <div class="panel-head">
            <div><h2>#{{ detail.video.rank }} {{ detail.video.title }}</h2><small class="muted">{{ detail.video.bvid }}</small></div>
            <RouterLink class="btn ghost sm" :to="`/runs/${runId}/videos/${detail.video.bvid}`">视频详情</RouterLink>
          </div>

          <div class="review-media">
            <div class="cover-wide"><img v-if="detail.video.cover_url" :src="detail.video.cover_url" alt="" /><div v-else class="cover placeholder">无封面</div></div>
            <div class="audio-box">
              <audio v-if="audioUrl" ref="audio" :src="audioUrl" controls @timeupdate="onTime"></audio>
              <div v-else class="muted small">无本地音频，仍可用文稿复核。</div>
              <small v-if="audioPages.length">P{{ audioPages[0].page }} 本地音频 · {{ Math.floor(currentTime) }}s</small>
            </div>
          </div>

          <div class="tabs">
            <button :class="{ active: activeTab === 'language' }" @click="choose('language')">1. 语言分类</button>
            <button :class="{ active: activeTab === 'quality' }" :disabled="!['L', 'M'].includes(form.classification)" @click="choose('quality')">2. 质量复核</button>
          </div>

          <div v-if="activeTab === 'language'" class="review-section">
            <p class="muted small">仅依据标题、封面、音频和元数据判断；分类阶段不展示 ASR 字数、覆盖率或 A8 结果。</p>
            <div class="field"><label>分类</label><div class="choice-row">
              <button v-for="(label, key) in classificationLabel" :key="key" class="choice" :class="{ selected: form.classification === key }" @click="form.classification = String(key)">{{ key }} · {{ label }}</button>
            </div></div>
            <div v-if="form.classification === 'M'" class="field-row">
              <div class="field"><label>语言区间开始（秒）</label><input v-model.number="form.spanStart" type="number" min="0" step="0.1" /></div>
              <div class="field"><label>语言区间结束（秒）</label><input v-model.number="form.spanEnd" type="number" min="0" step="0.1" /></div>
            </div>
            <div class="field"><label>抽听窗口</label>
              <div v-for="(window, i) in form.windows" :key="i" class="window-row">
                <span>{{ window.label }}</span>
                <input v-model.number="window.start_s" type="number" step="0.1" /><span>–</span>
                <input v-model.number="window.end_s" type="number" step="0.1" /><span>秒</span>
              </div>
            </div>
            <div class="field"><label>判断依据</label><textarea v-model="form.basis" rows="3" placeholder="记录听辨到的事实：语言类型、具体区间、不确定点"></textarea></div>
            <div v-if="saveError" class="notice error">{{ saveError }}</div>
            <div v-if="message" class="notice success">{{ message }}</div>
            <button class="btn" :disabled="saving" @click="saveLanguage">保存语言分类</button>
          </div>

          <div v-else class="review-section">
            <p class="muted small">仅 L/M 需要质量复核；原始 ASR 保留，校订作为独立记录。</p>
            <div class="quality-status">
              <button v-for="value in ['pass', 'fail', 'pending']" :key="value" class="choice" :class="{ selected: form.status === value }" @click="form.status = value">{{ value }}</button>
            </div>
            <div class="field"><label>文稿时间戳（点击定位音频）</label>
              <div class="transcript-picker">
                <button v-for="(seg, i) in segments.slice(0, 120)" :key="i" class="transcript-pick" :class="{ active: isActive(seg) }" @click="seek(Number(seg.start))">
                  <span>{{ seg.start }}–{{ seg.end }}s</span><span>{{ seg.text }}</span>
                </button>
              </div>
            </div>
            <div class="field"><label>人工校订</label>
              <div v-for="(item, i) in form.corrections" :key="i" class="correction-row">
                <input v-model.number="item.start_s" type="number" placeholder="start" />
                <input v-model.number="item.end_s" type="number" placeholder="end" />
                <input v-model="item.asr" placeholder="ASR 原文" />
                <input v-model="item.corrected" placeholder="校订文本" />
                <button class="btn ghost sm" @click="form.corrections.splice(i, 1)">删除</button>
              </div>
              <button class="btn ghost sm" @click="form.corrections.push({ start_s: 0, end_s: 0, asr: '', corrected: '', basis: '' })">＋ 校订</button>
            </div>
            <div v-if="quality?.corrections?.length" class="muted small">已保存 {{ quality.corrections.length }} 条校订；当前 revision {{ quality.revision }}。</div>
            <div v-if="saveError" class="notice error">{{ saveError }}</div>
            <div v-if="message" class="notice success">{{ message }}</div>
            <button class="btn" :disabled="saving" @click="saveQuality">保存质量复核</button>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>
