<template>
  <div class="layout">
    <!-- 侧边导航 -->
    <aside class="sidebar" :class="{ open: sidebarOpen }">
      <div class="sidebar-brand">
        <span class="logo-dot">L</span>
        <span>LinkHub</span>
      </div>
      <nav class="sidebar-nav">
        <router-link
          v-for="m in menus"
          :key="m.path"
          :to="m.path"
          class="nav-item"
          :class="{ active: isActive(m.path) }"
          @click="sidebarOpen = false"
        >
          <span class="nav-ico">{{ m.icon }}</span>
          <span>{{ m.title }}</span>
        </router-link>
      </nav>
      <div class="sidebar-foot">
        v1.0.0 · 仅限合法授权用途<br />
        本机部署 · 数据本地存储
      </div>
    </aside>
    <div class="sidebar-mask" :class="{ show: sidebarOpen }" @click="sidebarOpen = false"></div>

    <div class="main">
      <!-- 顶栏 -->
      <header class="topbar">
        <div class="topbar-left">
          <button class="icon-btn menu-toggle" @click="sidebarOpen = !sidebarOpen" aria-label="菜单">☰</button>
          <div class="breadcrumb">
            <span>LinkHub</span>
            <span class="sep">/</span>
            <span v-if="parentCrumb" class="hide-sm">{{ parentCrumb }}</span>
            <span v-if="parentCrumb" class="sep hide-sm">/</span>
            <span class="crumb-cur">{{ currentTitle }}</span>
          </div>
        </div>
        <div class="topbar-right">
          <!-- 通知 -->
          <div class="dropdown" v-click-outside="() => (notifyOpen = false)">
            <button class="icon-btn" style="position: relative" title="站内通知" @click="toggleNotify">
              🔔
              <span v-if="unread > 9" class="badge-dot">9+</span>
              <span v-else-if="unread > 0" class="badge-dot">{{ unread }}</span>
            </button>
            <div v-if="notifyOpen" class="dropdown-panel wide">
              <div class="row-between" style="padding: 6px 8px 8px">
                <b style="font-size: 13.5px">站内通知</b>
                <button class="btn btn-xs" :disabled="unread === 0 || markingAll" @click="readAll">
                  {{ markingAll ? '处理中...' : '全部已读' }}
                </button>
              </div>
              <div class="dropdown-sep"></div>
              <div v-if="notifyLoading" class="loading-block" style="padding: 18px"><span class="spinner"></span>加载中...</div>
              <div v-else-if="notifications.length === 0" class="empty" style="padding: 20px 10px">
                <div class="empty-icon">🔔</div>
                <div>暂无通知</div>
              </div>
              <div v-else style="max-height: 320px; overflow-y: auto">
                <div
                  v-for="n in notifications"
                  :key="n.id"
                  class="notify-item"
                  :class="{ unread: !n.is_read }"
                  @click="readOne(n)"
                >
                  <div class="row" style="gap: 6px; align-items: flex-start">
                    <span
                      class="badge"
                      :class="n.level === 'error' ? 'badge-danger' : n.level === 'warning' ? 'badge-warning' : 'badge-info'"
                      >{{ n.level === 'error' ? '失败' : n.level === 'warning' ? '警告' : '通知' }}</span
                    >
                    <div class="grow">
                      <div style="font-size: 13px; font-weight: 600">{{ n.title }}</div>
                      <div class="dim" style="margin-top: 2px; word-break: break-word">{{ n.content }}</div>
                      <div class="dim" style="margin-top: 3px">{{ fmtTime(n.created_at) }}</div>
                    </div>
                    <span v-if="!n.is_read" class="dot-unread"></span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 主题切换 -->
          <button class="icon-btn" :title="theme.isDark ? '切换为浅色' : '切换为深色'" @click="theme.toggle()">
            {{ theme.isDark ? '☀️' : '🌙' }}
          </button>

          <!-- 用户菜单 -->
          <div class="dropdown" v-click-outside="() => (userOpen = false)">
            <button class="user-chip" @click="userOpen = !userOpen">
              <span class="avatar">{{ (auth.displayName || 'U').slice(0, 1).toUpperCase() }}</span>
              <span class="uname">{{ auth.displayName }}</span>
              <span class="badge badge-muted" style="font-size: 11px">{{ auth.isAdmin ? '超管' : '用户' }}</span>
            </button>
            <div v-if="userOpen" class="dropdown-panel">
              <div style="padding: 8px 10px 6px">
                <div style="font-weight: 650">{{ auth.displayName }}</div>
                <div class="dim">{{ auth.user?.username }} · {{ auth.user?.role_name || auth.user?.role }}</div>
              </div>
              <div class="dropdown-sep"></div>
              <router-link class="dropdown-item" to="/profile" @click="userOpen = false">👤 个人中心</router-link>
              <router-link v-if="auth.isAdmin" class="dropdown-item" to="/settings" @click="userOpen = false">⚙️ 系统设置</router-link>
              <router-link v-else class="dropdown-item" to="/settings" @click="userOpen = false">⚙️ 设置 / Cookie</router-link>
              <div class="dropdown-sep"></div>
              <button class="dropdown-item" @click="doLogout">🚪 退出登录</button>
            </div>
          </div>
        </div>
      </header>

      <!-- 内容区 -->
      <main class="content">
        <router-view />
        <div class="disclaimer-bar">
          免责声明：本系统仅用于解析与下载用户拥有合法授权的内容，请遵守相关法律法规与平台服务条款，禁止用于侵权或非法用途。
        </div>
      </main>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useThemeStore } from '../stores/theme'
import { useToastStore } from '../stores/toast'
import { useConfirmStore } from '../stores/confirm'
import { listNotifications, markNotificationsRead, logout as apiLogout } from '../api'
import { fmtTime } from '../utils/format'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const theme = useThemeStore()
const toast = useToastStore()
const confirm = useConfirmStore()

const sidebarOpen = ref(false)
const notifyOpen = ref(false)
const userOpen = ref(false)
const notifications = ref([])
const unread = ref(0)
const notifyLoading = ref(false)
const markingAll = ref(false)
let timer = null

const menus = computed(() =>
  router
    .getRoutes()
    .find((r) => r.path === '/')
    .children.filter((c) => !c.meta.hidden && (!c.meta.admin || auth.isAdmin))
    .map((c) => ({ path: '/' + c.path, title: c.meta.title, icon: c.meta.icon }))
)

const isActive = (p) => route.path === p || route.path.startsWith(p + '/')
const currentTitle = computed(() => route.meta.title || '')
const parentCrumb = computed(() => {
  if (route.path === '/profile') return '用户中心'
  return ''
})

// 点击外部关闭下拉（局部指令 v-click-outside）
const vClickOutside = {
  mounted(el, binding) {
    el.__clickOutside__ = (e) => {
      if (!el.contains(e.target)) binding.value(e)
    }
    document.addEventListener('click', el.__clickOutside__)
  },
  unmounted(el) {
    document.removeEventListener('click', el.__clickOutside__)
  },
}

async function loadNotify(showLoading = false) {
  if (showLoading) notifyLoading.value = true
  try {
    const d = await listNotifications({ page: 1, page_size: 10 })
    notifications.value = d.items || []
    unread.value = d.unread || 0
  } catch {
    // 静默失败，不打断主流程
  } finally {
    notifyLoading.value = false
  }
}

async function toggleNotify() {
  notifyOpen.value = !notifyOpen.value
  userOpen.value = false
  if (notifyOpen.value) await loadNotify(true)
}

async function readAll() {
  markingAll.value = true
  try {
    await markNotificationsRead([])
    notifications.value = notifications.value.map((n) => ({ ...n, is_read: true }))
    unread.value = 0
    toast.ok('已全部标记为已读')
  } catch (e) {
    toast.err(e.message || '操作失败')
  } finally {
    markingAll.value = false
  }
}

async function readOne(n) {
  if (n.is_read) return
  try {
    await markNotificationsRead([n.id])
    n.is_read = true
    unread.value = Math.max(0, unread.value - 1)
  } catch {
    /* ignore */
  }
}

async function doLogout() {
  userOpen.value = false
  const yes = await confirm.ask({ title: '退出登录', message: '确定要退出当前账号吗？', confirmText: '退出' })
  if (!yes) return
  try {
    await apiLogout()
  } catch {
    /* 即使接口失败也清理本地登录态 */
  }
  auth.clear()
  toast.ok('已退出登录')
  router.replace('/login')
}

onMounted(() => {
  loadNotify()
  timer = setInterval(loadNotify, 20000)
})
onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<style scoped>
.notify-item {
  padding: 9px 10px;
  border-radius: 8px;
  cursor: pointer;
}
.notify-item:hover {
  background: var(--c-bg-hover);
}
.notify-item.unread {
  background: var(--c-primary-soft);
}
.notify-item + .notify-item {
  margin-top: 2px;
}
.dot-unread {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c-primary);
  flex-shrink: 0;
  margin-top: 6px;
}
</style>
