import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import HandoverView from '@/views/HandoverView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 转正交割专用工作台，必须放在 /:moduleKey 通配路由之前
    { path: '/handover', name: 'handover', component: HandoverView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
