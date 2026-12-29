import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './assets/main.css'
import { useThemeStore } from './stores/theme'
import { setUnauthorizedHandler } from './api/index.js'

const app = createApp(App)
const pinia = createPinia()
app.use(pinia)
app.use(router)

// 初始化主题（读取 localStorage）
useThemeStore().init()

// 401 统一处理：清理登录态并跳转登录页
setUnauthorizedHandler(() => {
  import('./stores/auth').then(({ useAuthStore }) => {
    const auth = useAuthStore()
    if (auth.isLogin) {
      auth.clear()
      const cur = router.currentRoute.value
      if (cur.path !== '/login') {
        router.replace({ path: '/login', query: { redirect: cur.fullPath } })
      }
    }
  })
})

app.mount('#app')
