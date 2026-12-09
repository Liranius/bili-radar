<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'

const route = useRoute()
const detail = ref<any>(null)
const loading = ref(true)
const error = ref('')
const activeTab = ref<'analysis' | 'transcript' | 'evidence'>('analysis')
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
    const data = await api(`/api/runs/${targetRun}/videos/${targetBvid}`)
    if (seq === requestSeq) detail.value = data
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
</script>

<template>
  <div>
    <div class="crumbs"><RouterLink to="/">研究任务</RouterLink> / <RouterLink :to="`/runs/${runId}`">运行</RouterLink> / <span>{{ bvid }}</span></div>
    <div v-if="loading" class="state loading">正在读取视频详情…</div>
    <div v-else-if="error" class="state error"><strong>无法打开视频</strong><p>{{ error }}</p><button class="btn" @click="load">重试</button></div>
    <template v-else-if="detail">
      <header class="page-head video-head">
        <div class="video-title-block">
          <p class="eyebrow">#{{ detail.video.rank }} · {{ detail.video.partition || '未分区' }}</p>
          <h1>{{ detail.video.title }}</h1>
          <p class="muted">{{ detail.video.author }} · {{ detail.video.pubdate }} · {{ detail.video.play }} 播放 · {{ detail.video.like }} 赞 · {{ detail.video.duration_s }} 秒</p>
        </div>
        <a v-if="detail.video.url" class="btn ghost" :href="detail.video.url" target="_blank" rel="noreferrer">原视频 ↗</a>
      </header>

      <div v-if="detail.degraded.length" class="notice">
        缺失产物：{{ detail.degraded.join(' / ') }}。页面按可用部分降级展示。
      </div>

      <div class="video-layout">
        <section class="panel media-panel">
          <div class="panel-head"><h2>媒体与文稿</h2><span class="pill">W2 音频联动</span></div>
          <div class="cover-wide">
            <img v-if="detail.video.cover_url" :src="detail.video.cover_url" alt="" />
            <div v-else class="cover placeholder">无封面</div>
          </div>
          <div class="audio-placeholder">
            <span>▶</span>
            <div>
              <strong>{{ hasAudio ? '音频将在 W2 接入' : '无本地音频' }}</strong>
              <small>{{ hasAudio ? 'W1 仅展示文稿时间戳；播放与波形由 W2 实现。' : '该视频没有可播放的本地音频。' }}</small>
            </div>
          </div>
          <div class="tabs">
            <button :class="{ active: activeTab === 'analysis' }" @click="activeTab = 'analysis'">分析</button>
            <button :class="{ active: activeTab === 'transcript' }" @click="activeTab = 'transcript'">文稿 {{ segments.length }}</button>
            <button :class="{ active: activeTab === 'evidence' }" @click="activeTab = 'evidence'">证据 {{ evidence.length }}</button>
          </div>

          <div v-if="activeTab === 'transcript'" class="transcript-list">
            <div v-if="!segments.length" class="state empty">无可用文稿。</div>
            <div v-for="(seg, i) in segments" :key="i" class="transcript-row">
              <span class="time">{{ seg.start }}–{{ seg.end }}s</span>
              <p>{{ seg.text }}</p>
            </div>
          </div>
          <div v-else-if="activeTab === 'evidence'" class="evidence-list">
            <div v-if="!evidence.length" class="state empty">无证据记录。</div>
            <article v-for="ev in evidence" :key="ev.id" class="evidence-item">
              <div><code>{{ ev.id }}</code><span class="pill">{{ ev.source }}</span></div>
              <p>{{ ev.sent_text }}</p>
              <small v-if="ev.original_text && ev.original_text !== ev.sent_text">本地原文：{{ ev.original_text }}</small>
            </article>
          </div>
          <div v-else class="analysis-summary">
            <div v-if="hook" class="hook-card">
              <span class="eyebrow">Hook · {{ hook.evidence_id }}</span>
              <p>“{{ hook.quote }}”</p>
              <small>{{ hook.why }}</small>
            </div>
            <div v-if="!claims.length" class="state empty">该视频尚无通过校验的分析。</div>
            <article v-for="(claim, i) in claims" :key="i" class="claim-card">
              <div class="claim-meta"><span class="pill">{{ claim.claim_type }}</span><code>{{ claim.evidence_id }}</code><span v-if="claim.verification === 'verified'" class="ok">已回查</span></div>
              <blockquote>{{ claim.quote }}</blockquote>
              <p class="muted">{{ claim.why }}</p>
              <div v-if="claim.time_anchor" class="muted">P{{ claim.time_anchor.page }} · {{ claim.time_anchor.start_s }}–{{ claim.time_anchor.end_s }}s</div>
            </article>
          </div>
        </section>

        <aside class="panel side-panel">
          <div class="panel-head"><h2>评分与结构</h2></div>
          <div class="score-grid">
            <div><span>Hook</span><strong>{{ detail.analysis?.scores?.hook ?? '—' }}</strong></div>
            <div><span>结构</span><strong>{{ detail.analysis?.scores?.structure ?? '—' }}</strong></div>
            <div><span>证据</span><strong>{{ detail.analysis?.scores?.evidence ?? '—' }}</strong></div>
            <div><span>情绪</span><strong>{{ detail.analysis?.scores?.emotion ?? '—' }}</strong></div>
          </div>
          <p class="muted small">评分依据见每条分析的 why 与 risks；空值表示该维度无足够证据。</p>
          <div class="divider"></div>
          <div v-if="structure.length">
            <h3>结构</h3>
            <div v-for="(block, i) in structure" :key="i" class="structure-row">
              <span class="pill">{{ block.role }}</span>
              <p>{{ block.summary }}</p>
              <small>P{{ block.page }} · {{ block.start_s }}–{{ block.end_s }}s</small>
            </div>
          </div>
          <div v-else class="muted small">该视频没有可靠结构块。</div>
          <div class="divider"></div>
          <h3>人工复核</h3>
          <p class="muted small">W2 接入语言分类、听辨和质量复核；W1 仅显示占位。</p>
          <button class="btn ghost full" disabled>W2 打开复核</button>
        </aside>
      </div>
    </template>
  </div>
</template>
