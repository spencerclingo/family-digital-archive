import { createRouter, createWebHistory } from 'vue-router'
import DashboardView from './views/DashboardView.vue'
import SearchView from './views/SearchView.vue'
import EmailView from './views/EmailView.vue'
import AttachmentView from './views/AttachmentView.vue'

async function isAuthenticated(): Promise<boolean> {
  try {
    const response = await fetch('/auth/session', { credentials: 'same-origin' })
    return response.ok
  } catch {
    return false
  }
}

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: () => import('./views/LoginView.vue'), meta: { public: true } },
    { path: '/', name: 'dashboard', component: DashboardView },
    { path: '/search', name: 'search', component: SearchView },
    { path: '/emails/:id', name: 'email', component: EmailView, props: true },
    { path: '/attachments/:id', name: 'attachment', component: AttachmentView, props: true },
    { path: '/settings', name: 'settings', component: () => import('./views/SettingsView.vue') },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(async (to) => {
  if (to.meta.public) return true
  if (await isAuthenticated()) return true
  return { path: '/login', query: { redirect: to.fullPath } }
})
