import { createRouter, createWebHashHistory } from 'vue-router'
import Dashboard from './views/Dashboard.vue'
import RunView from './views/RunView.vue'
import VideoView from './views/VideoView.vue'
import ReportView from './views/ReportView.vue'

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', component: Dashboard },
    { path: '/runs/:runId', component: RunView },
    { path: '/runs/:runId/videos/:bvid', component: VideoView },
    { path: '/runs/:runId/report', component: ReportView },
  ],
})
