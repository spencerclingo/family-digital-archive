import { createRouter, createWebHistory } from 'vue-router'
import DashboardView from './views/DashboardView.vue'
import SearchView from './views/SearchView.vue'
import EmailView from './views/EmailView.vue'
import AttachmentView from './views/AttachmentView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'dashboard', component: DashboardView },
    { path: '/search', name: 'search', component: SearchView },
    { path: '/emails/:id', name: 'email', component: EmailView, props: true },
    { path: '/attachments/:id', name: 'attachment', component: AttachmentView, props: true },
  ],
  scrollBehavior: () => ({ top: 0 }),
})
