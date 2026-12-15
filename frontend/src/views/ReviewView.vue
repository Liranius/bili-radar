<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { api, type RunSummary } from '../api'
import type {
  VideoDetail,
  Segment,
  Reviews,
  A8L,
  ListenWindow,
  Clip,
  Correction,
} from '../contracts'

const route = useRoute()
const router = useRouter()
const runId = computed(() => String(route.params.runId))
const selectedBvid = computed(() => String(route.params.bvid || ''))
const run = ref<RunSummary | null>(null)
const reviewData = ref<Reviews | null>(null)
const a8l = ref<A8L | null>(null)
const detail = ref<VideoDetail | null>(null)
const loadedRunId = ref('')
const loadedBvid = ref('')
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
  classification: 'U',
  languageBasis: '',
  languageRevision: 0,
  page: 1,
  windows: [] as ListenWindow[],
  spanStart: 0,
  spanEnd: 0,
  status: 'pending',
  qualityBasis: '',
  corrections: [] as Correction[],
  clips: [] as Clip[],
})
let seq = 0

const rows = computed(() => reviewData.value?.reviews || [])
const currentRow = computed(() => rows.value.find((row) => row.bvid === selectedBvid.value))
const language = computed(() => currentRow.value?.language || null)
const quality = computed(() => currentRow.value?.quality || null)
const segments = computed(() => detail.value?.transcript?.segments || [])
const audioPages = computed(() => detail.value?.audio?.pages || [])
const audioPage = ref(1)
const pendingSeek = ref<number | null>(null)
const audioUrl = computed(
  () => audioPages.value.find((item) => Number(item.page) === audioPage.value)?.url || '',
)
const pageDurations = computed(() => {
  const result: Record<number, number> = {}
  for (const page of detail.value?.transcript?.pages || []) {
    result[Number(page.page || 1)] = Number(page.duration_s || 0)
  }
  for (const page of audioPages.value) {
    if (!result[Number(page.page || 1)])
      result[Number(page.page || 1)] = Number(page.duration_s || 0)
  }
  return result
})
const savedLanguage = computed(() => language.value)
const canQuality = computed(() => {
  const classification = savedLanguage.value?.classification || ''
  return Boolean(
    detail.value &&
    savedLanguage.value &&
    ['L', 'M'].includes(classification) &&
    Number(savedLanguage.value.page || 1) === Number(audioPage.value),
  )
})
const qualitySegments = computed(() => {
  const page = Number(savedLanguage.value?.page || 1)
  return segments.value.filter((segment) => Number(segment.page || 1) === page)
})

function pageDuration(page: number): number {
  return Number(pageDurations.value[Number(page)] || detail.value?.video?.duration_s || 1)
}

function setPage(page: number, resetWindows = true) {
  const target = Math.max(1, Number(page) || 1)
  if (target === audioPage.value && form.value.page === target) return
  audioPage.value = target
  form.value.page = target
  if (!resetWindows) return
  if (savedLanguage.value && Number(savedLanguage.value.page || 1) === target) {
    form.value.windows = savedLanguage.value.windows?.length
      ? JSON.parse(JSON.stringify(savedLanguage.value.windows))
      : defaultWindows(pageDuration(target))
    form.value.spanStart = Number(savedLanguage.value.language_span?.[0] ?? 0)
    form.value.spanEnd = Number(
      savedLanguage.value.language_span?.[1] ?? Math.round(pageDuration(target)),
    )
  } else {
    form.value.windows = defaultWindows(pageDuration(target))
    form.value.spanStart = 0
    form.value.spanEnd = Math.round(pageDuration(target))
  }
}
const classificationLabel: Record<string, string> = {
  L: '语言为主',
  M: '语言+非语言',
  N: '非语言',
  U: '待确认',
}
const statusLabel: Record<string, string> = {
  unreviewed: '未开始',
  in_progress: '分类中',
  pass: '达标',
  fail: '未达标',
  sample_insufficient: '样本不足',
  no_language_samples: '无语言样本',
  stale: '复核过期',
  not_applicable: '不适用',
}

async function loadRun() {
  const current = ++seq
  loading.value = true
  error.value = ''
  try {
    const [r, reviews] = await Promise.all([
      api<RunSummary>(`/api/runs/${runId.value}`),
      api<Reviews>(`/api/runs/${runId.value}/reviews`),
    ])
    if (current !== seq) return
    run.value = r
    reviewData.value = reviews
    a8l.value = reviews.a8l
    if (reviews.reviews?.length && !selectedBvid.value) {
      await router.replace(`/runs/${runId.value}/reviews/${reviews.reviews[0].bvid}`)
    }
  } catch (e) {
    if (current === seq) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (current === seq) loading.value = false
  }
}

let detailSeq = 0
async function loadDetail() {
  if (!selectedBvid.value) {
    detail.value = null
    return
  }
  const seq = ++detailSeq
  const targetRun = runId.value
  const targetBvid = selectedBvid.value
  detailLoading.value = true
  saveError.value = ''
  message.value = ''
  detail.value = null
  loadedRunId.value = ''
  loadedBvid.value = ''
  try {
    const data = await api<VideoDetail>(`/api/runs/${targetRun}/videos/${targetBvid}`)
    if (seq !== detailSeq || targetRun !== runId.value || targetBvid !== selectedBvid.value) return
    if (String(data?.video?.bvid || '') !== targetBvid) return
    detail.value = data
    loadedRunId.value = targetRun
    loadedBvid.value = targetBvid
    activeTab.value = 'language'
    const row = rows.value.find((item) => item.bvid === targetBvid)
    const lang = row?.language
    const qual = row?.quality
    const page = Number(lang?.page || data.audio?.pages?.[0]?.page || 1)
    const duration = Number(pageDurations.value[page] || data?.video?.duration_s || 0)
    audioPage.value = page
    currentTime.value = 0
    form.value = {
      classification: lang?.classification || 'U',
      languageBasis: lang?.basis || '',
      languageRevision: Number(lang?.revision || 0),
      page,
      windows: lang?.windows?.length
        ? JSON.parse(JSON.stringify(lang.windows))
        : defaultWindows(duration),
      spanStart: Number(lang?.language_span?.[0] ?? 0),
      spanEnd: Number(lang?.language_span?.[1] ?? Math.round(duration)),
      status: row?.quality_current_status || (qual?.quality_effective ? qual.status : 'pending'),
      qualityBasis: qual?.basis || '',
      corrections: qual?.corrections?.length ? JSON.parse(JSON.stringify(qual.corrections)) : [],
      clips: qual?.clips?.length ? JSON.parse(JSON.stringify(qual.clips)) : [],
    }
  } catch (e) {
    if (seq === detailSeq) saveError.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

function defaultWindows(duration: number) {
  const total = Math.max(1, duration || 1)
  return [
    { label: '开头', start_s: 0, end_s: Math.min(30, total) },
    {
      label: '中段',
      start_s: Number((total * 0.4).toFixed(2)),
      end_s: Number((total * 0.6).toFixed(2)),
    },
    { label: '结尾', start_s: Number(Math.max(0, total - 30).toFixed(2)), end_s: total },
  ]
}

async function reloadAll() {
  await loadRun()
  await loadDetail()
}

function canSave(): boolean {
  if (saving.value || detailLoading.value || !detail.value) return false
  if (loadedBvid.value !== selectedBvid.value) return false
  if (loadedRunId.value !== runId.value) return false
  if (String(detail.value?.video?.bvid || '') !== loadedBvid.value) return false
  return true
}

async function saveLanguage() {
  if (!canSave()) return
  const targetBvid = selectedBvid.value
  const targetRun = runId.value
  saving.value = true
  saveError.value = ''
  message.value = ''
  try {
    const revision = Number(
      rows.value.find((item) => item.bvid === targetBvid)?.language?.revision || 0,
    )
    const payload = {
      classification: form.value.classification,
      basis: form.value.languageBasis,
      page: form.value.page,
      windows: form.value.windows,
      language_span: ['L', 'M'].includes(form.value.classification)
        ? [Number(form.value.spanStart), Number(form.value.spanEnd)]
        : null,
    }
    await api(`/api/runs/${targetRun}/reviews/language/${targetBvid}`, {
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
  if (!canSave() || !canQuality.value) return
  const targetBvid = selectedBvid.value
  const targetRun = runId.value
  saving.value = true
  saveError.value = ''
  message.value = ''
  try {
    const revision = Number(
      rows.value.find((item) => item.bvid === targetBvid)?.quality?.revision || 0,
    )
    const languagePage = Number(savedLanguage.value?.page || form.value.page)
    const payload = {
      classification: savedLanguage.value?.classification,
      status: form.value.status,
      page: languagePage,
      language_revision: Number(form.value.languageRevision || 0),
      basis: form.value.qualityBasis,
      clips: form.value.clips,
      corrections: form.value.corrections.filter((item) => item.corrected || item.asr),
    }
    await api(`/api/runs/${targetRun}/reviews/transcript/${targetBvid}`, {
      method: 'PUT',
      headers: { 'If-Match': String(revision) },
      body: JSON.stringify(payload),
    })
    await reloadAll()
    message.value = '质量复核已保存'
  } catch (e) {
    const text = e instanceof Error ? e.message : String(e)
    saveError.value = text
    if (text.includes('语言分类已更新') || text.includes('409')) {
      await reloadAll()
      saveError.value = '语言分类已更新，请刷新并基于最新分类重新复核'
    }
  } finally {
    saving.value = false
  }
}

async function importM4() {
  saving.value = true
  saveError.value = ''
  message.value = ''
  try {
    const result = await api<{ imported: { language: number; quality: number } }>(
      `/api/runs/${runId.value}/reviews/import`,
      { method: 'POST' },
    )
    await reloadAll()
    message.value = `已导入 ${result.imported.language} 条分类、${result.imported.quality} 条质量复核`
  } catch (e) {
    saveError.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}

function applyPending() {
  if (!audio.value || pendingSeek.value === null) return
  audio.value.currentTime = Math.max(0, pendingSeek.value)
  audio.value.play().catch(() => undefined)
  pendingSeek.value = null
}

function seek(page: number, start: number) {
  const target = Math.max(1, Number(page) || 1)
  if (!audioPages.value.some((item) => Number(item.page) === target)) return
  if (activeTab.value === 'quality' && Number(savedLanguage.value?.page || 1) !== target) return
  setPage(target)
  pendingSeek.value = Math.max(0, Number(start) || 0)
  void nextTick(() => {
    if (audio.value && audio.value.readyState >= 1) applyPending()
  })
}

function onTime() {
  if (audio.value) currentTime.value = audio.value.currentTime
}

function isActive(segment: Segment) {
  return (
    Number(segment.page || 1) === audioPage.value &&
    currentTime.value >= Number(segment.start) &&
    currentTime.value < Number(segment.end)
  )
}

function choose(name: string) {
  if (name === 'quality') {
    if (!savedLanguage.value || !['L', 'M'].includes(savedLanguage.value.classification)) return
    setPage(Number(savedLanguage.value.page || 1), false)
    audioPage.value = Number(savedLanguage.value.page || 1)
    form.value.page = Number(savedLanguage.value.page || 1)
    if (!canQuality.value) return
  }
  activeTab.value = name as 'language' | 'quality'
}

watch(
  () => [route.params.runId, route.params.bvid],
  async () => {
    if (!reviewData.value || reviewData.value.run_id !== route.params.runId) await loadRun()
    await nextTick()
    await loadDetail()
  },
  { immediate: true },
)
</script>

<template>
  <div>
    <div class="crumbs">
      <RouterLink to="/">研究任务</RouterLink> /
      <RouterLink :to="`/runs/${runId}`">运行</RouterLink> /
      <span>人工复核</span>
    </div>
    <div v-if="loading" class="state loading">正在读取复核数据…</div>
    <div v-else-if="error" class="state error">
      <strong>无法打开复核中心</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="reloadAll">重试</button>
    </div>
    <template v-else-if="run">
      <header class="page-head">
        <div>
          <p class="eyebrow">
            {{ run.mode === 'ranking' ? '全站排行榜' : '关键词运行' }} · 人工复核
          </p>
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
          <span class="eyebrow">语言样本复核（A8-L）</span>
          <strong>{{ a8l?.numerator ?? '—' }}/{{ a8l?.denominator ?? '—' }}</strong>
          <span
            class="pill"
            :class="
              a8l?.status === 'pass' ? 'good' : a8l?.status === 'not_applicable' ? 'warn' : 'bad'
            "
          >
            {{ statusLabel[a8l?.status || ''] || a8l?.status || '—' }}
          </span>
        </div>
        <div class="a8l-counts">
          <span title="语言为主">语言为主 {{ a8l?.counts?.L ?? '—' }}</span
          ><span title="语言+非语言">混合 {{ a8l?.counts?.M ?? '—' }}</span>
          <span title="非语言">非语言 {{ a8l?.counts?.N ?? '—' }}</span
          ><span title="待确认">待确认 {{ a8l?.counts?.U ?? '—' }}</span>
          <span v-if="a8l?.ratio !== undefined"
            >比例 {{ Math.round((a8l.ratio || 0) * 100) }}% · 门槛
            {{ Math.round((a8l.target || 0.7) * 100) }}%</span
          >
        </div>
        <p v-if="a8l?.reasons?.length" class="muted small">{{ a8l.reasons.join('；') }}</p>
      </section>

      <div class="review-layout">
        <section class="panel review-list-panel">
          <div class="panel-head">
            <h2>待复核视频</h2>
            <span class="muted">{{ rows.length }} 条</span>
          </div>
          <div class="review-rows">
            <RouterLink
              v-for="row in rows"
              :key="row.bvid"
              :to="`/runs/${runId}/reviews/${row.bvid}`"
              class="review-row"
              :class="{ selected: row.bvid === selectedBvid }"
            >
              <span class="rank">#{{ row.rank }}</span>
              <span class="review-row-main"
                ><strong>{{ row.title }}</strong
                ><small>{{ row.bvid }}</small></span
              >
              <span
                class="pill"
                :class="
                  row.language?.classification === 'L' || row.language?.classification === 'M'
                    ? 'good'
                    : row.language?.classification
                      ? 'warn'
                      : ''
                "
              >
                {{ row.language?.classification || '未分类' }}
              </span>
              <span
                class="pill"
                :class="
                  row.quality_current_status === 'pass'
                    ? 'good'
                    : row.quality_current_status === 'fail'
                      ? 'bad'
                      : 'warn'
                "
              >
                {{
                  row.quality_current_status === 'pending' && row.quality
                    ? '待复核'
                    : row.quality_current_status || '—'
                }}
              </span>
              <span v-if="row.language_stale || row.quality_stale" class="pill bad"
                >复核已过期</span
              >
            </RouterLink>
          </div>
        </section>

        <section v-if="detail" class="panel review-editor">
          <div class="panel-head">
            <div>
              <h2>#{{ detail.video.rank }} {{ detail.video.title }}</h2>
              <small class="muted">{{ detail.video.bvid }}</small>
            </div>
            <RouterLink class="btn ghost sm" :to="`/runs/${runId}/videos/${detail.video.bvid}`"
              >视频详情</RouterLink
            >
          </div>

          <div class="review-media">
            <div class="cover-wide">
              <img v-if="detail.video.cover_url" :src="detail.video.cover_url" alt="" />
              <div v-else class="cover placeholder">无封面</div>
            </div>
            <div class="audio-box">
              <audio
                v-if="audioUrl"
                ref="audio"
                :src="audioUrl"
                controls
                @timeupdate="onTime"
                @loadedmetadata="applyPending"
              ></audio>
              <div v-else class="muted small">无本地音频，仍可用文稿复核。</div>
              <div v-if="audioPages.length > 1" class="page-switch">
                <button
                  v-for="item in audioPages"
                  :key="item.page"
                  class="choice"
                  :class="{ selected: Number(item.page) === audioPage }"
                  @click="seek(Number(item.page), 0)"
                >
                  P{{ item.page }}
                </button>
              </div>
              <small v-if="audioPages.length"
                >P{{ audioPage }} 本地音频 · {{ Math.floor(currentTime) }}s</small
              >
            </div>
          </div>

          <div class="tabs">
            <button :class="{ active: activeTab === 'language' }" @click="choose('language')">
              1. 语言分类
            </button>
            <button
              :class="{ active: activeTab === 'quality' }"
              :disabled="!canQuality"
              @click="choose('quality')"
            >
              2. 质量复核
            </button>
          </div>

          <div v-if="activeTab === 'language'" class="review-section">
            <p class="muted small">
              仅依据标题、封面、音频和元数据判断；分类阶段不展示 ASR 字数、覆盖率或 A8 结果。
            </p>
            <div class="field">
              <label>分类</label>
              <div class="choice-row">
                <button
                  v-for="(label, key) in classificationLabel"
                  :key="key"
                  class="choice"
                  :class="{ selected: form.classification === key }"
                  @click="form.classification = String(key)"
                >
                  {{ key }} · {{ label }}
                </button>
              </div>
            </div>
            <div v-if="form.classification === 'M'" class="field-row">
              <div class="field">
                <label>语言区间开始（秒）</label
                ><input
                  v-model.number="form.spanStart"
                  aria-label="语言区间开始（秒）"
                  type="number"
                  min="0"
                  step="0.1"
                />
              </div>
              <div class="field">
                <label>语言区间结束（秒）</label
                ><input
                  v-model.number="form.spanEnd"
                  aria-label="语言区间结束（秒）"
                  type="number"
                  min="0"
                  step="0.1"
                />
              </div>
            </div>
            <div class="field">
              <label>抽听窗口</label>
              <div v-for="(window, i) in form.windows" :key="i" class="window-row">
                <span>{{ window.label }}</span>
                <input
                  v-model.number="window.start_s"
                  :aria-label="window.label + '开始（秒）'"
                  type="number"
                  step="0.1"
                /><span>–</span>
                <input
                  v-model.number="window.end_s"
                  :aria-label="window.label + '结束（秒）'"
                  type="number"
                  step="0.1"
                /><span>秒</span>
              </div>
            </div>
            <div class="field">
              <label>实际评价分 P</label
              ><span class="muted small"
                >P{{ form.page }} · {{ Math.round(pageDuration(form.page)) }} 秒</span
              >
            </div>
            <div class="field">
              <label>判断依据</label
              ><textarea
                v-model="form.languageBasis"
                aria-label="语言分类依据"
                rows="3"
                placeholder="记录听辨到的事实：语言类型、具体区间、不确定点"
              ></textarea>
            </div>
            <div v-if="saveError" class="notice error">{{ saveError }}</div>
            <div v-if="message" class="notice success">{{ message }}</div>
            <button class="btn" :disabled="!canSave() || saving" @click="saveLanguage">
              保存语言分类
            </button>
          </div>

          <div v-else-if="canQuality" class="review-section">
            <p class="muted small">仅 L/M 需要质量复核；原始 ASR 保留，校订作为独立记录。</p>
            <div class="quality-status">
              <button
                v-for="value in ['pass', 'fail', 'pending']"
                :key="value"
                class="choice"
                :class="{ selected: form.status === value }"
                @click="form.status = value"
              >
                {{ value }}
              </button>
            </div>
            <div v-if="form.clips.length" class="field">
              <label>原始抽听片段</label>
              <div class="clip-list">
                <button
                  v-for="(clip, i) in form.clips"
                  :key="i"
                  class="clip-row"
                  @click="seek(Number(clip.page || 1), Number(clip.start_s))"
                >
                  <strong>{{ clip.id || 'clip' }}</strong>
                  <span>P{{ clip.page || 1 }} · {{ clip.start_s }}–{{ clip.end_s }}s</span>
                  <span class="pill" :class="clip.result === 'missing' ? 'bad' : 'good'">{{
                    clip.result
                  }}</span>
                  <small v-if="clip.note">{{ clip.note }}</small>
                </button>
              </div>
            </div>
            <div class="field">
              <label>质量判断依据</label
              ><textarea v-model="form.qualityBasis" aria-label="质量判断依据" rows="2"></textarea>
            </div>
            <div class="field">
              <label>文稿时间戳（点击定位音频）</label>
              <div class="transcript-picker">
                <button
                  v-for="(seg, i) in qualitySegments"
                  :key="i"
                  class="transcript-pick"
                  :class="{ active: isActive(seg) }"
                  @click="seek(Number(seg.page || 1), Number(seg.start))"
                >
                  <span>P{{ seg.page || 1 }} · {{ seg.start }}–{{ seg.end }}s</span
                  ><span>{{ seg.text }}</span>
                </button>
              </div>
            </div>
            <div class="field">
              <label>人工校订</label>
              <div v-for="(item, i) in form.corrections" :key="i" class="correction-row">
                <input
                  v-model.number="item.start_s"
                  aria-label="校订开始（秒）"
                  type="number"
                  placeholder="start"
                />
                <input
                  v-model.number="item.end_s"
                  aria-label="校订结束（秒）"
                  type="number"
                  placeholder="end"
                />
                <input v-model="item.asr" aria-label="ASR 原文" placeholder="ASR 原文" />
                <input v-model="item.corrected" aria-label="校订文本" placeholder="校订文本" />
                <button
                  class="btn ghost sm"
                  @click="seek(Number(item.page || form.page), Number(item.start_s))"
                >
                  定位
                </button>
                <button class="btn ghost sm" @click="form.corrections.splice(i, 1)">删除</button>
              </div>
              <button
                class="btn ghost sm"
                @click="
                  form.corrections.push({
                    page: form.page,
                    start_s: 0,
                    end_s: 0,
                    asr: '',
                    corrected: '',
                    basis: '',
                  })
                "
              >
                ＋ 校订
              </button>
            </div>
            <div v-if="quality?.corrections?.length" class="muted small">
              已保存 {{ quality.corrections.length }} 条校订；当前 revision {{ quality.revision }}。
            </div>
            <div v-if="saveError" class="notice error">{{ saveError }}</div>
            <div v-if="message" class="notice success">{{ message }}</div>
            <button class="btn" :disabled="!canSave() || saving" @click="saveQuality">
              保存质量复核
            </button>
          </div>
        </section>
      </div>
    </template>
  </div>
</template>
