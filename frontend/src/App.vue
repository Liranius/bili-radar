<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { initSession } from './api'

const ready = ref(false)
const error = ref('')
const help = ref<HTMLDialogElement | null>(null)

onMounted(async () => {
  try {
    await initSession()
    ready.value = true
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  }
})
</script>

<template>
  <div v-if="error" class="auth-error">
    <div class="auth-card">
      <h1>bili-radar</h1>
      <p class="muted">本地访问令牌无效或已过期。</p>
      <p>{{ error }}</p>
      <p class="muted">请从终端重新打开 <code>bili-radar web</code> 输出的带 token 链接。</p>
    </div>
  </div>
  <div v-else-if="!ready" class="loading-page">正在连接本地工作台…</div>
  <div v-else class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">br</span>
        <div>
          <strong>bili-radar</strong>
          <small>本地研究工作台</small>
        </div>
      </div>
      <nav>
        <RouterLink to="/" class="nav-link">研究任务</RouterLink>
        <button class="nav-link nav-button" aria-haspopup="dialog" @click="help?.showModal()">
          使用说明
        </button>
      </nav>
      <div class="sidebar-note">
        <span class="dot green"></span> 本地研究
        <p>复核写入 data/gui，不修改源运行目录。</p>
      </div>
    </aside>
    <main class="main">
      <RouterView />
    </main>
    <dialog ref="help" class="help-modal" aria-labelledby="help-title" @click.self="help?.close()">
      <section class="help-body">
        <div class="card-head">
          <h2 id="help-title">这个工作台怎么用</h2>
          <button class="btn tiny ghost" @click="help?.close()">关闭</button>
        </div>
        <ol class="help-steps">
          <li><strong>新建研究</strong>：输入关键词或选择排行榜，最多采集 10 条视频。</li>
          <li><strong>等待采集与文稿</strong>：系统在后台发现候选、采集数据并生成可用文稿。</li>
          <li><strong>数据复核</strong>：到运行页查看视频列表；需要人工确认时进入“复核中心”。</li>
          <li><strong>Agent 交接</strong>：生成任务书，交给 Agent 分析；返回文件后提交校验。</li>
          <li>
            <strong>报告与选题</strong
            >：分析通过后生成报告，下载结果，并在选题清单中标记采用/暂存/弃用。
          </li>
        </ol>
        <h3>常见词是什么意思</h3>
        <dl class="help-terms">
          <dt>证据回查</dt>
          <dd>关键结论能否在文稿或元数据中找到原句和位置。</dd>
          <dt>可用文稿</dt>
          <dd>视频是否有足够完整、可核验的文稿；没有时分析会受限。</dd>
          <dt>语言复核</dt>
          <dd>对语言类和技术类样本进行人工复核后的质量检查结果。</dd>
          <dt>待处理分析</dt>
          <dd>还没有通过 Agent 分析校验的视频。</dd>
          <dt>有效报告</dt>
          <dd>与当前任务书和分析批次匹配、可以放心查看的报告。</dd>
        </dl>
        <p class="muted small">
          页面顶部或运行页会给出“当前建议”，按建议按钮继续即可。所有复核数据写入本地，不修改源运行目录。
        </p>
      </section>
    </dialog>
  </div>
</template>
