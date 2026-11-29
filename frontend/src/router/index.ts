import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import TeamRegistrationView from '@/views/TeamRegistrationView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/team_registration', name: 'team_registration', component: TeamRegistrationView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
