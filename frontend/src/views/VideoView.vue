<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { api } from '../api'
import type { VideoDetail, Evidence, Segment } from '../contracts'

const route = useRoute()
const detail = ref<VideoDetail | null>(null)
const loading = ref(true)
const error = ref('')
const activeTab = ref<'analysis' | 'transcript' | 'evidence'>('analysis')
const claimTypeLabels: Record<string, string> = {
  title_claim: '标题断言',
  non_title_claim: '正文断言',
}
const roleLabels: Record<string, string> = {
  hook: '开场钩子',
  setup: '背景铺垫',
  build: '展开论证',
  payoff: '结论/爆点',
  transition: '过渡',
}
const runId = computed(() => String(route.params.runId))
const bvid = computed(() => String(route.params.bvid))
let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  const targetRun = runId.value
  const targetBvid = bvid.value
  loading.value = true
  error.value = ''
  detail.value = null
  activeTab.value = 'analysis'
  try {
    const data = await api<VideoDetail>(`/api/runs/${targetRun}/videos/${targetBvid}`)
    if (seq === requestSeq) {
      detail.value = data
      audioPage.value = Number(data.audio?.pages?.[0]?.page || 1)
      currentTime.value = 0
    }
  } catch (e) {
    if (seq === requestSeq) error.value = e instanceof Error ? e.message : String(e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}
watch(() => [route.params.runId, route.params.bvid], load, { immediate: true })

const claims = computed(() => detail.value?.analysis?.highlights || [])
const hook = computed(() => detail.value?.analysis?.hook || null)
const structure = computed(() => detail.value?.analysis?.structure || [])
const segments = computed(() => detail.value?.transcript?.segments || [])
const evidence = computed(() => detail.value?.evidence || [])
const hasAudio = computed(() => !(detail.value?.degraded || []).includes('audio'))
const audio = ref<HTMLAudioElement | null>(null)
const currentTime = ref(0)
const audioPage = ref(1)
const pendingSeek = ref<number | null>(null)
const audioPages = computed(() => detail.value?.audio?.pages || [])
const audioUrl = computed(
  () => audioPages.value.find((item) => Number(item.page) === audioPage.value)?.url || '',
)

function applyPending() {
  if (!audio.value || pendingSeek.value === null) return
  audio.value.currentTime = Math.max(0, pendingSeek.value)
  audio.value.play().catch(() => undefined)
  pendingSeek.value = null
}

function seek(page: number, start: number) {
  const target = Math.max(1, Number(page) || 1)
  if (!audioPages.value.some((item) => Number(item.page) === target)) return
  audioPage.value = target
  pendingSeek.value = Math.max(0, Number(start) || 0)
  void nextTick(() => {
    if (audio.value && audio.value.readyState >= 1) applyPending()
  })
}

function onTime() {
  if (audio.value) currentTime.value = audio.value.currentTime
}

function isActive(seg: Segment) {
  return (
    Number(seg.page || 1) === audioPage.value &&
    currentTime.value >= Number(seg.start) &&
    currentTime.value < Number(seg.end)
  )
}

function evidenceAnchor(ev: Evidence): { page: number; start: number } | null {
  const raw = ev?.time_s ?? ev?.start_s ?? ev?.time_anchor?.start_s
  if (raw === undefined || raw === null) return null
  return { page: Number(ev.page || ev.time_anchor?.page || 1), start: Number(raw) }
}
</script>

<template>
  <div>
    <div class="crumbs">
      <RouterLink to="/">研究任务</RouterLink> /
      <RouterLink :to="`/runs/${runId}`">运行</RouterLink> / <span>{{ bvid }}</span>
    </div>
    <div v-if="loading" class="state loading">正在读取视频详情…</div>
    <div v-else-if="error" class="state error">
      <strong>无法打开视频</strong>
      <p>{{ error }}</p>
      <button class="btn" @click="load">重试</button>
    </div>
    <template v-else-if="detail">
      <header class="page-head video-head">
        <div class="video-title-block">
          <p class="eyebrow">#{{ detail.video.rank }} · {{ detail.video.partition || '未分区' }}</p>
          <h1>{{ detail.video.title }}</h1>
          <p class="muted">
            {{ detail.video.author }} · {{ detail.video.pubdate }} · {{ detail.video.play }} 播放 ·
            {{ detail.video.like }} 赞 · {{ detail.video.duration_s }} 秒
          </p>
        </div>
        <a
          v-if="detail.video.url"
          class="btn ghost"
          :href="detail.video.url"
          target="_blank"
          rel="noreferrer"
          >原视频 ↗</a
        >
      </header>

      <div v-if="detail.degraded.length" class="notice">
        缺失产物：{{ detail.degraded.join(' / ') }}。页面按可用部分降级展示。
      </div>

      <div class="video-layout">
        <section class="panel media-panel">
          <div class="panel-head">
            <h2>媒体与文稿</h2>
            <span class="pill">音频与文稿</span>
          </div>
          <div class="cover-wide">
            <img v-if="detail.video.cover_url" :src="detail.video.cover_url" alt="" />
            <div v-else class="cover placeholder">无封面</div>
          </div>
          <div class="audio-player">
            <audio
              v-if="audioUrl"
              ref="audio"
              :src="audioUrl"
              controls
              @timeupdate="onTime"
              @loadedmetadata="applyPending"
            ></audio>
            <div v-else class="audio-placeholder">
              <span>▶</span>
              <div>
                <strong>{{ hasAudio ? '无本地音频' : '无本地音频' }}</strong
                ><small>可继续浏览文稿与证据。</small>
              </div>
            </div>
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
            <small v-if="audioUrl" class="muted"
              >P{{ audioPage }} · 当前位置 {{ Math.floor(currentTime) }}s ·
              点击文稿/证据行可定位</small
            >
          </div>
          <div class="tabs">
            <button :class="{ active: activeTab === 'analysis' }" @click="activeTab = 'analysis'">
              分析
            </button>
            <button
              :class="{ active: activeTab === 'transcript' }"
              @click="activeTab = 'transcript'"
            >
              文稿 {{ segments.length }}
            </button>
            <button :class="{ active: activeTab === 'evidence' }" @click="activeTab = 'evidence'">
              证据 {{ evidence.length }}
            </button>
          </div>

          <div v-if="activeTab === 'transcript'" class="transcript-list">
            <div v-if="!segments.length" class="state empty">无可用文稿。</div>
            <button
              v-for="(seg, i) in segments"
              :key="i"
              class="transcript-row"
              :class="{ active: isActive(seg) }"
              @click="seek(Number(seg.page || 1), Number(seg.start))"
            >
              <span class="time">P{{ seg.page || 1 }} · {{ seg.start }}–{{ seg.end }}s</span>
              <p>{{ seg.text }}</p>
            </button>
          </div>
          <div v-else-if="activeTab === 'evidence'" class="evidence-list">
            <div v-if="!evidence.length" class="state empty">无证据记录。</div>
            <button
              v-for="ev in evidence"
              :key="ev.id"
              type="button"
              class="evidence-item"
              :class="{ clickable: evidenceAnchor(ev) }"
              @click="
                evidenceAnchor(ev) && seek(evidenceAnchor(ev)!.page, evidenceAnchor(ev)!.start)
              "
            >
              <div>
                <code>{{ ev.id }}</code
                ><span class="pill">{{ ev.source }}</span
                ><small v-if="evidenceAnchor(ev)" class="muted"
                  >P{{ evidenceAnchor(ev)!.page }} · {{ evidenceAnchor(ev)!.start }}s</small
                >
              </div>
              <p>{{ ev.sent_text }}</p>
              <small v-if="ev.original_text && ev.original_text !== ev.sent_text"
                >本地原文：{{ ev.original_text }}</small
              >
            </button>
          </div>
          <div v-else class="analysis-summary">
            <div v-if="hook" class="hook-card">
              <span class="eyebrow">开场钩子 · {{ hook.evidence_id }}</span>
              <p>“{{ hook.quote }}”</p>
              <small>{{ hook.why }}</small>
            </div>
            <div v-if="!claims.length" class="state empty">该视频尚无通过校验的分析。</div>
            <article v-for="(claim, i) in claims" :key="i" class="claim-card">
              <div class="claim-meta">
                <span class="pill">{{ claimTypeLabels[claim.claim_type] || claim.claim_type }}</span
                ><code>{{ claim.evidence_id }}</code
                ><span v-if="claim.verification === 'verified'" class="ok">已回查</span>
              </div>
              <blockquote>{{ claim.quote }}</blockquote>
              <p class="muted">{{ claim.why }}</p>
              <button
                v-if="claim.time_anchor"
                class="anchor-link"
                @click="
                  seek(Number(claim.time_anchor.page || 1), Number(claim.time_anchor.start_s))
                "
              >
                定位 P{{ claim.time_anchor.page }} · {{ claim.time_anchor.start_s }}–{{
                  claim.time_anchor.end_s
                }}s
              </button>
            </article>
          </div>
        </section>

        <aside class="panel side-panel">
          <div class="panel-head"><h2>评分与结构</h2></div>
          <div class="score-grid">
            <div>
              <span>开场钩子</span><strong>{{ detail.analysis?.scores?.hook ?? '—' }}</strong>
            </div>
            <div>
              <span>结构</span><strong>{{ detail.analysis?.scores?.structure ?? '—' }}</strong>
            </div>
            <div>
              <span>证据</span><strong>{{ detail.analysis?.scores?.evidence ?? '—' }}</strong>
            </div>
            <div>
              <span>情绪</span><strong>{{ detail.analysis?.scores?.emotion ?? '—' }}</strong>
            </div>
          </div>
          <p class="muted small">评分依据见每条分析的 why 与 risks；空值表示该维度无足够证据。</p>
          <div class="divider"></div>
          <div v-if="structure.length">
            <h3>结构</h3>
            <div v-for="(block, i) in structure" :key="i" class="structure-row">
              <span class="pill">{{ roleLabels[block.role] || block.role }}</span>
              <p>{{ block.summary }}</p>
              <small>P{{ block.page }} · {{ block.start_s }}–{{ block.end_s }}s</small>
            </div>
          </div>
          <div v-else class="muted small">该视频没有可靠结构块。</div>
          <div class="divider"></div>
          <h3>人工复核</h3>
          <p v-if="detail.review?.language" class="muted small">
            分类 {{ detail.review.language.classification || '—' }} · 质量
            {{ detail.review.quality_current_status || '待复核' }}
            <span v-if="detail.review.language_stale || detail.review.quality_stale">
              · 复核已过期</span
            >
          </p>
          <p v-else class="muted small">尚未进行语言分类与质量复核。</p>
          <RouterLink class="btn full" :to="`/runs/${runId}/reviews/${bvid}`"
            >打开复核中心</RouterLink
          >
        </aside>
      </div>
    </template>
  </div>
</template>
