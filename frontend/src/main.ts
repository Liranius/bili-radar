import { createApp } from 'vue'

import App from './App.vue'
import { router } from './router'

import './style.css'

function showFatal(message: string) {
  const host = document.querySelector('#app')
  if (!host) return
  host.innerHTML = ''
  const box = document.createElement('div')
  box.className = 'auth-error'
  box.innerHTML =
    '<div class="auth-card"><h1>bili-radar 页面错误</h1><p></p><p class="muted">请打开浏览器控制台或重新启动本地服务。</p></div>'
  const p = box.querySelector('p')
  if (p) p.textContent = message
  host.appendChild(box)
}

const app = createApp(App)
app.config.errorHandler = (err) => {
  showFatal(err instanceof Error ? err.stack || err.message : String(err))
}
window.addEventListener('unhandledrejection', (event) => {
  showFatal(
    event.reason instanceof Error
      ? event.reason.stack || event.reason.message
      : String(event.reason),
  )
})
app.use(router).mount('#app')
