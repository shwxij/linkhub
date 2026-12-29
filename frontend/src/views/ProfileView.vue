<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">个人中心</div>
        <div class="page-sub">修改昵称与登录密码</div>
      </div>
    </div>

    <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 14px; align-items: start">
      <div class="card">
        <div class="card-title">基本信息</div>
        <div class="row" style="gap: 12px; margin-bottom: 14px">
          <span class="avatar" style="width: 46px; height: 46px; font-size: 19px">{{ (auth.displayName || 'U').slice(0, 1).toUpperCase() }}</span>
          <div>
            <div style="font-weight: 650; font-size: 15px">{{ auth.user?.nickname || auth.user?.username }}</div>
            <div class="dim">{{ auth.user?.username }} · {{ auth.user?.role_name || auth.user?.role }}</div>
          </div>
        </div>
        <div class="field">
          <label>昵称</label>
          <input class="input" v-model.trim="nickname" maxlength="64" placeholder="显示名称" />
          <span class="field-hint">昵称用于界面展示，不影响登录</span>
        </div>
        <div class="field">
          <label>角色 / 权限</label>
          <div class="row">
            <span class="badge" :class="auth.isAdmin ? 'badge-danger' : 'badge-muted'">{{ auth.isAdmin ? '超级管理员（全部权限）' : '普通用户（仅本人数据）' }}</span>
          </div>
        </div>
        <div class="field">
          <label>注册时间</label>
          <div class="dim">{{ fmtTime(auth.user?.created_at) }}</div>
        </div>
        <button class="btn btn-primary" :disabled="savingProfile || !nickname || nickname === auth.user?.nickname" @click="saveProfile">
          <span v-if="savingProfile" class="spinner"></span>保存昵称
        </button>
      </div>

      <div class="card">
        <div class="card-title">修改密码</div>
        <form @submit.prevent="savePwd" novalidate>
          <div class="field">
            <label>原密码<span class="req">*</span></label>
            <input class="input" v-model="pwd.old" type="password" placeholder="请输入当前密码" autocomplete="current-password" maxlength="128" />
          </div>
          <div class="field">
            <label>新密码<span class="req">*</span></label>
            <input class="input" v-model="pwd.new1" type="password" placeholder="至少 8 位" autocomplete="new-password" maxlength="64" />
          </div>
          <div class="field">
            <label>确认新密码<span class="req">*</span></label>
            <input class="input" v-model="pwd.new2" type="password" placeholder="再次输入新密码" autocomplete="new-password" maxlength="64" />
          </div>
          <div v-if="pwdError" class="alert alert-danger" style="margin-bottom: 10px">{{ pwdError }}</div>
          <button class="btn btn-primary" type="submit" :disabled="savingPwd || !pwd.old || !pwd.new1 || !pwd.new2">
            <span v-if="savingPwd" class="spinner"></span>修改密码
          </button>
        </form>
        <div class="alert alert-info" style="margin-top: 12px">修改密码后需要重新登录。</div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, watch, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useToastStore } from '../stores/toast'
import { useConfirmStore } from '../stores/confirm'
import { updateProfile, changePassword, logout as apiLogout } from '../api'
import { fmtTime } from '../utils/format'

const auth = useAuthStore()
const toast = useToastStore()
const confirm = useConfirmStore()
const router = useRouter()

const nickname = ref(auth.user?.nickname || '')
const savingProfile = ref(false)
const savingPwd = ref(false)
const pwdError = ref('')
const pwd = reactive({ old: '', new1: '', new2: '' })

watch(
  () => auth.user?.nickname,
  (v) => {
    if (v !== undefined) nickname.value = v || ''
  }
)

async function saveProfile() {
  if (!nickname.value) {
    toast.warn('昵称不能为空')
    return
  }
  if (savingProfile.value) return
  savingProfile.value = true
  try {
    await updateProfile(nickname.value)
    await auth.fetchMe()
    toast.ok('昵称已更新')
  } catch (e) {
    toast.err(e.message || '保存失败')
  } finally {
    savingProfile.value = false
  }
}

async function savePwd() {
  pwdError.value = ''
  if (pwd.new1.length < 8) {
    pwdError.value = '新密码至少 8 位'
    return
  }
  if (pwd.new1 !== pwd.new2) {
    pwdError.value = '两次输入的新密码不一致'
    return
  }
  if (pwd.new1 === pwd.old) {
    pwdError.value = '新密码不能与原密码相同'
    return
  }
  if (savingPwd.value) return
  savingPwd.value = true
  try {
    await changePassword(pwd.old, pwd.new1)
    toast.ok('密码已修改，请重新登录')
    pwd.old = pwd.new1 = pwd.new2 = ''
    // 清理登录态并跳转登录页
    setTimeout(async () => {
      try {
        await apiLogout()
      } catch {
        /* ignore */
      }
      auth.clear()
      router.replace('/login')
    }, 700)
  } catch (e) {
    pwdError.value = e.message || '修改密码失败'
    toast.err(e.message || '修改密码失败')
  } finally {
    savingPwd.value = false
  }
}

onMounted(() => {
  auth.fetchMe().catch(() => {})
})
</script>
