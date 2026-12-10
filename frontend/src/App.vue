<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { initSession } from './api'

const ready = ref(false)
const error = ref('')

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
      <p class="muted">
        请从终端重新打开 <code>bili-radar web</code> 输出的带 token 链接。
      </p>
    </div>
  </div>
  <div v-else-if="!ready" class="loading-page">正在连接本地工作台…</div>
  <div v-else class="app-shell">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark">br</span>
        <div>
          <strong>bili-radar</strong>
          <small>研究工作台 · W2</small>
        </div>
      </div>
      <nav>
        <RouterLink to="/" class="nav-link">研究任务</RouterLink>
      </nav>
      <div class="sidebar-note">
        <span class="dot green"></span> 本地研究
        <p>复核写入 data/gui，不修改源运行目录。</p>
      </div>
    </aside>
    <main class="main">
      <RouterView />
    </main>
  </div>
</template>
