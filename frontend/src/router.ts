import { createRouter, createWebHashHistory } from 'vue-router'

import AgentView from './views/AgentView.vue'
import Dashboard from './views/Dashboard.vue'
import ReportView from './views/ReportView.vue'
import ReviewView from './views/ReviewView.vue'
import RunView from './views/RunView.vue'
import VideoView from './views/VideoView.vue'

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', component: Dashboard },
    { path: '/runs/:runId', component: RunView },
    { path: '/runs/:runId/videos/:bvid', component: VideoView },
    { path: '/runs/:runId/agent', component: AgentView },
    { path: '/runs/:runId/report', component: ReportView },
    { path: '/runs/:runId/reviews/:bvid?', component: ReviewView },
  ],
})
