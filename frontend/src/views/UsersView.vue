<template>
  <div class="page">
    <div class="page-head">
      <div>
        <div class="page-title">用户管理</div>
        <div class="page-sub">账号与角色管理 · 不能禁用/删除自己 · 至少保留一个可用超级管理员</div>
      </div>
      <div class="row">
        <button class="btn btn-sm" :disabled="loading" @click="load()"><span v-if="loading" class="spinner"></span>刷新</button>
        <button class="btn btn-primary btn-sm" @click="openCreate">＋ 新增用户</button>
      </div>
    </div>

    <div class="card">
      <div class="row-between" style="margin-bottom: 12px">
        <div class="filter-bar">
          <input class="input w-search" v-model.trim="filters.q" placeholder="搜索用户名 / 昵称" @keyup.enter="search(1)" />
          <button class="btn btn-sm" @click="search(1)">查询</button>
          <button class="btn btn-sm" @click="resetFilters">重置</button>
        </div>
        <span class="dim">共 {{ total }} 个用户</span>
      </div>

      <div v-if="errorMsg" class="alert alert-danger" style="margin-bottom: 10px">{{ errorMsg }}</div>

      <DataTable :items="items" :columns="columns" :loading="loading" empty-text="未找到用户" icon="👥">
        <template #cell-username="{ row }">
          <div class="row" style="gap: 6px">
            <span class="avatar">{{ (row.nickname || row.username).slice(0, 1).toUpperCase() }}</span>
            <div>
              <div style="font-weight: 600">{{ row.username }}<span v-if="row.id === auth.user?.id" class="badge badge-info" style="margin-left: 5px; font-size: 10px">当前</span></div>
              <div class="dim">{{ row.nickname }}</div>
            </div>
          </div>
        </template>
        <template #cell-role_name="{ row }">
          <span class="badge" :class="row.role === 'super_admin' ? 'badge-danger' : 'badge-muted'">{{ row.role === 'super_admin' ? '超级管理员' : '普通用户' }}</span>
        </template>
        <template #cell-is_active="{ row }">
          <span class="badge" :class="row.is_active ? 'badge-success' : 'badge-muted'">{{ row.is_active ? '正常' : '已禁用' }}</span>
        </template>
        <template #cell-created_at="{ row }"><span class="dim">{{ fmtTime(row.created_at) }}</span></template>
        <template #cell-actions="{ row }">
          <div class="actions">
            <button class="btn btn-xs" @click="openEdit(row)">编辑</button>
            <button class="btn btn-xs" @click="openReset(row)">重置密码</button>
            <button
              v-if="row.is_active"
              class="btn btn-xs btn-ghost"
              :disabled="row.id === auth.user?.id"
              :title="row.id === auth.user?.id ? '不能禁用自己' : ''"
              @click="toggleActive(row)"
            >
              禁用
            </button>
            <button
              v-else
              class="btn btn-xs btn-ghost"
              :disabled="row.id === auth.user?.id"
              @click="toggleActive(row)"
            >
              启用
            </button>
            <button class="btn btn-xs btn-ghost" :disabled="row.id === auth.user?.id" :title="row.id === auth.user?.id ? '不能删除自己' : ''" @click="remove(row)">删除</button>
          </div>
        </template>
      </DataTable>

      <Pagination :total="total" v-model:page="filters.page" v-model:page-size="filters.page_size" :sizes="[10, 20, 50]" @change="load()" />
    </div>

    <!-- 新增/编辑弹窗 -->
    <BaseModal v-model="editVisible" :title="editing ? `编辑用户 · ${editing.username}` : '新增用户'" size="sm">
      <form @submit.prevent="submitEdit" novalidate>
        <div class="field">
          <label>用户名<span class="req">*</span></label>
          <input class="input" v-model.trim="editForm.username" :disabled="!!editing" placeholder="仅字母/数字/下划线，2-64 位" maxlength="64" />
        </div>
        <div v-if="!editing" class="field">
          <label>初始密码<span class="req">*</span></label>
          <input class="input" v-model="editForm.password" type="text" placeholder="至少 8 位" maxlength="64" autocomplete="new-password" />
        </div>
        <div class="field">
          <label>昵称</label>
          <input class="input" v-model.trim="editForm.nickname" placeholder="显示名称（可选）" maxlength="64" />
        </div>
        <div class="field">
          <label>角色<span class="req">*</span></label>
          <select class="select" v-model="editForm.role_code" :disabled="editing && editing.id === auth.user?.id">
            <option value="user">普通用户</option>
            <option value="super_admin">超级管理员</option>
          </select>
          <span v-if="editing && editing.id === auth.user?.id" class="field-hint">不能降级自己的超级管理员角色</span>
        </div>
        <div v-if="editForm.error" class="alert alert-danger">{{ editForm.error }}</div>
      </form>
      <template #footer>
        <button class="btn" @click="editVisible = false">取消</button>
        <button class="btn btn-primary" :disabled="saving" @click="submitEdit"><span v-if="saving" class="spinner"></span>{{ editing ? '保存' : '创建' }}</button>
      </template>
    </BaseModal>

    <!-- 重置密码弹窗 -->
    <BaseModal v-model="resetVisible" :title="`重置密码 · ${resetTarget?.username || ''}`" size="sm">
      <div class="field">
        <label>新密码<span class="req">*</span></label>
        <input class="input" v-model="resetPwd" type="text" placeholder="至少 8 位" maxlength="64" autocomplete="new-password" />
        <span class="field-hint">重置后请通知用户使用新密码登录</span>
      </div>
      <div v-if="resetError" class="alert alert-danger">{{ resetError }}</div>
      <template #footer>
        <button class="btn" @click="resetVisible = false">取消</button>
        <button class="btn btn-primary" :disabled="saving" @click="submitReset"><span v-if="saving" class="spinner"></span>确认重置</button>
      </template>
    </BaseModal>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import DataTable from '../components/DataTable.vue'
import Pagination from '../components/Pagination.vue'
import BaseModal from '../components/BaseModal.vue'
import { useToastStore } from '../stores/toast'
import { useConfirmStore } from '../stores/confirm'
import { useAuthStore } from '../stores/auth'
import { listUsers, createUser, updateUser, deleteUser, resetUserPassword } from '../api'
import { fmtTime } from '../utils/format'

const toast = useToastStore()
const confirm = useConfirmStore()
const auth = useAuthStore()

const items = ref([])
const total = ref(0)
const loading = ref(false)
const errorMsg = ref('')
const saving = ref(false)
const filters = reactive({ q: '', page: 1, page_size: 10 })

const columns = [
  { key: 'username', label: '用户' },
  { key: 'role_name', label: '角色', width: '120px' },
  { key: 'is_active', label: '状态', width: '84px' },
  { key: 'created_at', label: '创建时间', width: '150px' },
  { key: 'actions', label: '操作', cls: 'col-actions', width: '260px' },
]

function search(p = 1) {
  filters.page = p
  load()
}
function resetFilters() {
  filters.q = ''
  filters.page = 1
  load()
}

async function load() {
  loading.value = true
  errorMsg.value = ''
  try {
    const d = await listUsers({ q: filters.q, page: filters.page, page_size: filters.page_size })
    items.value = d.items || []
    total.value = d.total || 0
  } catch (e) {
    errorMsg.value = e.message || '加载用户列表失败'
  } finally {
    loading.value = false
  }
}

// ---- 新增 / 编辑 ----
const editVisible = ref(false)
const editing = ref(null)
const editForm = reactive({ username: '', password: '', nickname: '', role_code: 'user', error: '' })

function openCreate() {
  editing.value = null
  Object.assign(editForm, { username: '', password: '', nickname: '', role_code: 'user', error: '' })
  editVisible.value = true
}
function openEdit(row) {
  editing.value = row
  Object.assign(editForm, {
    username: row.username,
    password: '',
    nickname: row.nickname || '',
    role_code: row.role,
    error: '',
  })
  editVisible.value = true
}

async function submitEdit() {
  editForm.error = ''
  if (!editing.value) {
    if (!editForm.username) {
      editForm.error = '请输入用户名'
      return
    }
    if (!/^[a-zA-Z0-9_]{2,64}$/.test(editForm.username)) {
      editForm.error = '用户名仅限字母/数字/下划线，长度 2-64'
      return
    }
    if (!editForm.password || editForm.password.length < 8) {
      editForm.error = '初始密码至少 8 位'
      return
    }
  }
  if (saving.value) return
  saving.value = true
  try {
    if (editing.value) {
      const payload = { nickname: editForm.nickname || editForm.username }
      if (editForm.role_code !== editing.value.role) payload.role_code = editForm.role_code
      await updateUser(editing.value.id, payload)
      toast.ok('用户已更新')
    } else {
      await createUser({
        username: editForm.username,
        password: editForm.password,
        nickname: editForm.nickname || editForm.username,
        role_code: editForm.role_code,
      })
      toast.ok('用户已创建')
    }
    editVisible.value = false
    await load()
  } catch (e) {
    editForm.error = e.message || '保存失败'
    toast.err(e.message || '保存失败')
  } finally {
    saving.value = false
  }
}

// ---- 启用/禁用 ----
async function toggleActive(row) {
  if (row.id === auth.user?.id) {
    toast.warn('不能禁用自己')
    return
  }
  const target = !row.is_active
  const yes = await confirm.ask({
    title: target ? '启用用户' : '禁用用户',
    message: target ? `确定启用用户「${row.username}」？` : `确定禁用用户「${row.username}」？禁用后该用户将无法登录。`,
    confirmText: target ? '启用' : '禁用',
    danger: !target,
  })
  if (!yes) return
  try {
    await updateUser(row.id, { is_active: target })
    toast.ok(target ? '用户已启用' : '用户已禁用')
    await load()
  } catch (e) {
    toast.err(e.message || '操作失败')
  }
}

// ---- 删除 ----
async function remove(row) {
  if (row.id === auth.user?.id) {
    toast.warn('不能删除自己')
    return
  }
  const yes = await confirm.ask({
    title: '删除用户',
    message: `确定删除用户「${row.username}」？\n删除为逻辑删除，该账号将被禁用且无法再登录。`,
    confirmText: '删除',
    danger: true,
  })
  if (!yes) return
  try {
    await deleteUser(row.id)
    toast.ok('用户已删除')
    await load()
  } catch (e) {
    toast.err(e.message || '删除失败')
  }
}

// ---- 重置密码 ----
const resetVisible = ref(false)
const resetTarget = ref(null)
const resetPwd = ref('')
const resetError = ref('')

function openReset(row) {
  resetTarget.value = row
  resetPwd.value = ''
  resetError.value = ''
  resetVisible.value = true
}
async function submitReset() {
  resetError.value = ''
  if (!resetPwd.value || resetPwd.value.length < 8) {
    resetError.value = '新密码至少 8 位'
    return
  }
  if (saving.value) return
  saving.value = true
  try {
    await resetUserPassword(resetTarget.value.id, resetPwd.value)
    toast.ok('密码已重置')
    resetVisible.value = false
  } catch (e) {
    resetError.value = e.message || '重置失败'
    toast.err(e.message || '重置失败')
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>
