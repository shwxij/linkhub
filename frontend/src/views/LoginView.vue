<template>
  <div class="auth-wrap">
    <div class="auth-card">
      <div class="auth-logo">
        <span class="auth-logo-badge">L</span>
        <div>
          <h1>LinkHub</h1>
          <div class="dim">链接解析与下载任务管理系统</div>
        </div>
      </div>

      <div class="auth-mode-tabs">
        <button type="button" class="auth-mode-tab" :class="{ active: mode === 'login' }" @click="switchMode('login')">登录</button>
        <button type="button" class="auth-mode-tab" :class="{ active: mode === 'register' }" @click="switchMode('register')">注册账号</button>
      </div>

      <form style="margin-top: 16px" @submit.prevent="submit" novalidate>
        <div class="field">
          <label>用户名<span class="req">*</span></label>
          <input
            v-model.trim="form.username"
            class="input"
            placeholder="字母、数字、下划线，2-64 位"
            autocomplete="username"
            maxlength="64"
            required
          />
          <span v-if="mode === 'register' && touched && form.username && !usernameOk" class="field-error">
            用户名仅限字母、数字、下划线，长度 2-64 位
          </span>
        </div>

        <div v-if="mode === 'register'" class="field">
          <label>昵称<span class="dim">（可选）</span></label>
          <input v-model.trim="form.nickname" class="input" placeholder="展示名称，留空则使用用户名" maxlength="64" />
        </div>

        <div class="field">
          <label>密码<span class="req">*</span></label>
          <div style="position: relative">
            <input
              v-model="form.password"
              class="input"
              :type="showPwd ? 'text' : 'password'"
              :placeholder="mode === 'register' ? '8-64 位，需同时包含字母和数字' : '请输入密码'"
              :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
              maxlength="128"
              required
              style="padding-right: 44px"
            />
            <button
              type="button"
              class="icon-btn"
              style="position: absolute; right: 3px; top: 50%; transform: translateY(-50%)"
              :title="showPwd ? '隐藏密码' : '显示密码'"
              @click="showPwd = !showPwd"
            >
              {{ showPwd ? '🙈' : '👁' }}
            </button>
          </div>
          <span v-if="mode === 'register' && touched && form.password && !passwordOk" class="field-error">
            密码长度需为 8-64 位，不能包含空白字符，且需同时包含字母和数字
          </span>
        </div>

        <div v-if="mode === 'register'" class="field">
          <label>确认密码<span class="req">*</span></label>
          <input
            v-model="form.confirm"
            class="input"
            :type="showPwd ? 'text' : 'password'"
            placeholder="再次输入密码"
            autocomplete="new-password"
            maxlength="128"
            required
          />
          <span v-if="touched && form.confirm && form.confirm !== form.password" class="field-error">两次输入的密码不一致</span>
        </div>

        <div v-if="errorMsg" class="alert alert-danger" style="margin-bottom: 10px">{{ errorMsg }}</div>

        <button class="btn btn-primary btn-block" type="submit" :disabled="loading || !canSubmit" style="height: 40px; margin-top: 6px">
          <span v-if="loading" class="spinner"></span>
          {{ loading ? (mode === 'register' ? '注册中...' : '登录中...') : mode === 'register' ? '注 册 并 登 录' : '登 录' }}
        </button>
      </form>

      <div class="row-between" style="margin-top: 14px; font-size: 12.5px">
        <span class="dim">
          {{ mode === 'login' ? '没有账号？点击上方「注册账号」自助创建' : '已有账号？点击上方「登录」' }}
        </span>
        <button class="btn btn-ghost btn-xs" type="button" @click="theme.toggle()">
          {{ theme.isDark ? '☀️ 浅色' : '🌙 深色' }}
        </button>
      </div>

      <div class="auth-tip">
        本系统仅用于解析与下载用户拥有合法授权的内容，请遵守相关法律法规与平台服务条款。<br />
        默认仅监听本机（127.0.0.1），未对公网开放；自助注册的账号为普通用户，仅可查看与管理自己的任务、文件与日志。
      </div>
    </div>
  </div>
</template>

<script setup>
import { reactive, ref, computed, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useThemeStore } from '../stores/theme'
import { useToastStore } from '../stores/toast'
import { login, register } from '../api'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()
const theme = useThemeStore()
const toast = useToastStore()

const mode = ref('login')
const form = reactive({ username: '', password: '', nickname: '', confirm: '' })
const showPwd = ref(false)
const loading = ref(false)
const errorMsg = ref('')
const touched = ref(false)

const usernameOk = computed(() => /^[a-zA-Z0-9_]{2,64}$/.test(form.username || ''))
const passwordOk = computed(() => {
  const p = form.password || ''
  return p.length >= 8 && p.length <= 64 && !/\s/.test(p) && /[a-zA-Z]/.test(p) && /\d/.test(p)
})
const canSubmit = computed(() => {
  if (!form.username || !form.password) return false
  if (mode.value === 'register') {
    return usernameOk.value && passwordOk.value && !!form.confirm && form.confirm === form.password
  }
  return true
})

watch(
  () => form.username,
  () => {
    touched.value = true
  }
)

function switchMode(m) {
  if (mode.value === m) return
  mode.value = m
  errorMsg.value = ''
  touched.value = false
  form.password = ''
  form.confirm = ''
  form.nickname = ''
}

function localValidate() {
  if (!form.username || !form.password) return '请输入用户名和密码'
  if (mode.value === 'register') {
    if (!usernameOk.value) return '用户名仅限字母、数字、下划线，长度 2-64 位'
    if (!passwordOk.value) return '密码长度需为 8-64 位，不能包含空白字符，且需同时包含字母和数字'
    if (!form.confirm) return '请再次输入密码以确认'
    if (form.confirm !== form.password) return '两次输入的密码不一致'
  }
  return ''
}

async function submit() {
  errorMsg.value = ''
  const v = localValidate()
  if (v) {
    errorMsg.value = v
    return
  }
  loading.value = true
  try {
    let res
    if (mode.value === 'register') {
      res = await register({ username: form.username, password: form.password, nickname: form.nickname || null })
    } else {
      res = await login(form.username, form.password)
    }
    // 兼容返回 {code:0,data:{token,user}} 或直接 data
    const payload = res?.data ?? res
    auth.setAuth(payload.token, payload.user)
    auth.checked = true
    if (mode.value === 'register') {
      toast.ok(`注册成功，已自动登录，欢迎 ${payload.user?.nickname || payload.user?.username}`)
    } else {
      toast.ok(`欢迎回来，${payload.user?.nickname || payload.user?.username}`)
    }
    const redirect = typeof route.query.redirect === 'string' && route.query.redirect.startsWith('/') ? route.query.redirect : '/dashboard'
    router.replace(redirect)
  } catch (e) {
    errorMsg.value = e.message || (mode.value === 'register' ? '注册失败' : '登录失败')
    if (mode.value !== 'register') form.password = ''
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.auth-mode-tabs {
  display: flex;
  gap: 6px;
  margin-top: 18px;
  padding: 4px;
  border-radius: 10px;
  background: var(--c-bg-soft);
  border: 1px solid var(--c-border);
}
.auth-mode-tab {
  flex: 1;
  height: 34px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--c-text-2);
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s;
}
.auth-mode-tab.active {
  background: var(--c-bg-elev);
  color: var(--c-primary);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08);
}
.field-error {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  color: var(--c-danger);
}
</style>
