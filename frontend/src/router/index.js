import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useTitle } from '../utils/page'

const routes = [
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue'), meta: { public: true, title: '登录' } },
  {
    path: '/',
    component: () => import('../layouts/AppLayout.vue'),
    redirect: '/dashboard',
    children: [
      { path: 'dashboard', name: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { title: '仪表盘', icon: '📊' } },
      { path: 'parse', name: 'parse', component: () => import('../views/ParseView.vue'), meta: { title: '解析下载', icon: '🔍' } },
      { path: 'tasks', name: 'tasks', component: () => import('../views/TasksView.vue'), meta: { title: '任务中心', icon: '📋' } },
      { path: 'files', name: 'files', component: () => import('../views/FilesView.vue'), meta: { title: '文件库', icon: '📁' } },
      { path: 'logs', name: 'logs', component: () => import('../views/LogsView.vue'), meta: { title: '日志', icon: '📜' } },
      { path: 'settings', name: 'settings', component: () => import('../views/SettingsView.vue'), meta: { title: '设置', icon: '⚙️' } },
      { path: 'users', name: 'users', component: () => import('../views/UsersView.vue'), meta: { title: '用户管理', icon: '👥', admin: true } },
      { path: 'profile', name: 'profile', component: () => import('../views/ProfileView.vue'), meta: { title: '个人中心', hidden: true } },
    ],
  },
  { path: '/:pathMatch(.*)*', redirect: '/dashboard' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior: () => ({ top: 0 }),
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (to.meta.public) {
    if (auth.isLogin && to.path === '/login') return '/dashboard'
    return true
  }
  if (!auth.isLogin) {
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  // 校验登录态（仅首次进入）
  if (!auth.checked) {
    try {
      await auth.fetchMe()
    } catch {
      auth.clear()
      return { path: '/login', query: { redirect: to.fullPath } }
    }
  }
  if (to.meta.admin && !auth.isAdmin) {
    return '/dashboard'
  }
  return true
})

router.afterEach((to) => {
  useTitle(to.meta.title ? `${to.meta.title} · LinkHub` : 'LinkHub')
})

export default router
